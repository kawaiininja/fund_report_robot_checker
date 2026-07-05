import { ref, watch, inject } from 'vue'
import {
  listModules,
  listStates,
  patchState,
  getState,
  getDraft,
  upsertDraft,
  deleteDraft,
  extractConflictError,
} from '@/api/pageConfig'
import { debounce } from '@/utils/debounce'

/**
 * 封装页面配置与视图状态持久化的相关逻辑
 */
export function usePageConfig(pageKey: string = 'rules_engine') {
  const isHydrating = ref(true)
  const moduleVersions = ref<Record<string, number>>({})
  const tabMeta = ref<Record<string, { label: string; icon: string; ruleKind?: string }>>({})
  
  // 加载模块定义
  async function loadPageModules(fallbackTabMeta: Record<string, any> = {}) {
    try {
      const res = await listModules({ pageKey })
      if (res && res.modules && res.modules.length > 0) {
        const metaMap: Record<string, any> = {}
        res.modules
          .filter(m => !['_global', 'rule_forms'].includes(m.moduleKey))
          .sort((a, b) => a.sortOrder - b.sortOrder)
          .forEach(m => {
            metaMap[m.moduleKey] = {
              label: m.displayName,
              icon: m.icon || '📌',
              ruleKind: m.ruleKind || undefined
            }
          })
        tabMeta.value = metaMap
      } else {
        tabMeta.value = fallbackTabMeta
      }
    } catch (e) {
      console.warn('Failed to load page modules, using fallback', e)
      tabMeta.value = fallbackTabMeta
    }
    return tabMeta.value
  }

  // 加载所有的视图状态并调用对应的 handler 注入到组件 ref 中
  async function loadPageStates(stateHandlers: Record<string, (data: Record<string, any>) => void>) {
    isHydrating.value = true
    try {
      const res = await listStates(pageKey)
      if (res && res.states) {
        res.states.forEach(state => {
          moduleVersions.value[state.moduleKey] = state.version
          if (stateHandlers[state.moduleKey]) {
            stateHandlers[state.moduleKey](state.stateData as Record<string, any>)
          }
        })
      }
    } catch (e) {
      console.warn('Failed to load view states', e)
    } finally {
      // 延迟关闭水合状态，避免 watch 立即触发
      setTimeout(() => { isHydrating.value = false }, 100)
    }
  }

  // 保存单一模块的视图状态（支持 409 自动重试）
  async function saveStateDebounced(
    moduleKey: string, 
    stateData: Record<string, unknown>, 
    changeType: 'autosave' | 'explicit' = 'autosave',
    onConflictResolved?: (mergedData: Record<string, any>) => void,
    retryCount: number = 0
  ) {
    if (isHydrating.value) return

    try {
      const version = moduleVersions.value[moduleKey] || 0
      const res = await patchState(moduleKey, { stateData, version, changeType }, pageKey)
      moduleVersions.value[moduleKey] = res.version
    } catch (e: any) {
      const conflict = extractConflictError(e)
      if (conflict && retryCount < 3) {
        console.warn(`Version conflict for ${moduleKey}, retrying (${retryCount + 1}/3)...`, conflict)
        const toast: any = inject('toast', null)
        if (toast && toast.warning && retryCount === 0) {
          toast.warning(`视图状态已在其它设备更新，正在自动合并拉取...`)
        }
        
        try {
          const latestState = await getState(moduleKey, pageKey)
          if (latestState) {
            moduleVersions.value[moduleKey] = latestState.version
            // 使用拉取到的最新版本号，以及本地要提交的变更，发起重试
            await saveStateDebounced(moduleKey, stateData, changeType, onConflictResolved, retryCount + 1)
            
            // 重试成功后，如果有合并回调，调用回调以同步其它设备修改的字段
            if (onConflictResolved && latestState.stateData) {
              onConflictResolved(latestState.stateData)
            }
          }
        } catch (reloadErr) {
          console.error(`Failed to reload and retry state for ${moduleKey}`, reloadErr)
        }
      } else {
        console.error(`Failed to save state for ${moduleKey}`, e)
        const toast: any = inject('toast', null)
        if (toast && toast.error) {
          toast.error(`同步视图状态失败，请刷新页面重试。`)
        }
      }
    }
  }

  // 快捷绑定：给定 refs 对象，自动生成 watch 和 stateHandler
  function bindStateToConfig(
    moduleKey: string, 
    stateRefs: Record<string, any>, 
    options: {
      delay?: number
      immediateKeys?: string[]
    } = {}
  ) {
    const delay = options.delay ?? 1000
    const immediateKeys = options.immediateKeys ?? []

    // 1. 生成用于 loadPageStates 的 handler
    const handler = (data: Record<string, any>) => {
      for (const key in stateRefs) {
        if (data[key] !== undefined) {
          stateRefs[key].value = data[key]
        }
      }
    }

    // 2. 生成具体执行保存的方法
    const performSave = (changeType: 'autosave' | 'explicit') => {
      if (isHydrating.value) return
      const stateData: Record<string, any> = {}
      for (const key in stateRefs) {
        stateData[key] = stateRefs[key].value
      }
      
      // 冲突解决回调：使用 isHydrating 阻止循环触发 watch
      const onConflictResolved = (mergedData: Record<string, any>) => {
        isHydrating.value = true
        handler(mergedData)
        // 回填本地修改，保持用户输入的字段在最前
        for (const key in stateRefs) {
          stateData[key] = stateRefs[key].value
        }
        setTimeout(() => { isHydrating.value = false }, 100)
      };

      saveStateDebounced(moduleKey, stateData, changeType, onConflictResolved)
    }

    // 3. 防抖的高频保存 (autosave) 和直接保存的低频保存 (explicit)
    const saveAutosave = () => performSave('autosave')
    const debouncedSave = debounce(saveAutosave, delay)

    const saveExplicit = () => {
      debouncedSave.cancel() // 清除挂起的防抖
      performSave('explicit')
    }

    // 4. 监听每个 ref 的变化
    for (const key in stateRefs) {
      watch(stateRefs[key], () => {
        if (isHydrating.value) return
        if (immediateKeys.includes(key)) {
          saveExplicit()
        } else {
          debouncedSave()
        }
      }, { deep: true })
    }

    return handler
  }

  // ---- 表单草稿包装 ----
  async function loadDraft(moduleKey: string, draftType: string, targetId?: string) {
    return await getDraft(moduleKey, { draftType, targetId, pageKey })
  }

  async function saveDraft(moduleKey: string, draftType: string, draftData: Record<string, any>, version: number = 1, targetId?: string) {
    return await upsertDraft(moduleKey, {
      pageKey,
      draftType,
      targetId,
      draftData,
      version
    })
  }

  async function removeDraft(moduleKey: string, draftType: string, targetId?: string) {
    return await deleteDraft(moduleKey, { draftType, targetId, pageKey })
  }

  return {
    isHydrating,
    tabMeta,
    loadPageModules,
    loadPageStates,
    bindStateToConfig,
    loadDraft,
    saveDraft,
    removeDraft
  }
}

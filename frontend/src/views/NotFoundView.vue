<template>
  <div class="not-found-page">
    <div class="not-found-content">
      <div class="error-code">404</div>
      <h1>页面不存在</h1>
      <p>你访问的页面可能已被移除或暂时不可用</p>
      <button @click="goHome" class="back-btn">返回首页</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()

function goHome() {
  router.push('/dashboard')
}
</script>

<style scoped>
.not-found-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f8fafc;
}

.not-found-content {
  text-align: center;
}

.error-code {
  font-size: 120px;
  font-weight: 700;
  color: #e2e8f0;
  line-height: 1;
}

h1 {
  font-size: 24px;
  color: #1e293b;
  margin: 16px 0 8px;
}

p {
  color: #64748b;
  font-size: 15px;
  margin-bottom: 24px;
}

.back-btn {
  padding: 10px 24px;
  background: #6366f1;
  color: white;
  border: none;
  border-radius: 8px;
  font-size: 14px;
  cursor: pointer;
}

.back-btn:hover {
  opacity: 0.9;
}
</style>

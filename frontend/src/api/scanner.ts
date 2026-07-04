/**
 * 文件夹扫描接口
 */
import client from './client'

export interface ScannerStatus {
  running: boolean
  watchDir: string | null
  processedCount: number
}

export interface ScannerConfig {
  watchDir: string
  targetDir?: string | null
  /** @deprecated 使用 targetDir */
  processedDir?: string | null
  intervalSeconds?: number
}

function mapScannerStatus(data: any): ScannerStatus {
  return {
    running: data.running,
    watchDir: data.watch_dir,
    processedCount: data.processed_count,
  }
}

export async function getScannerStatus(): Promise<ScannerStatus> {
  const res = await client.get('/scanner/status')
  return mapScannerStatus(res.data)
}

export async function configureScanner(config: ScannerConfig): Promise<any> {
  const body: any = {
    watch_dir: config.watchDir,
    target_dir: config.targetDir || config.processedDir || null,
    processed_dir: config.targetDir || config.processedDir || null,
    interval_seconds: config.intervalSeconds || 60,
  }
  const res = await client.post('/scanner/configure', body)
  return res.data
}

export async function startScanner(): Promise<any> {
  const res = await client.post('/scanner/start')
  return res.data
}

export async function stopScanner(): Promise<any> {
  const res = await client.post('/scanner/stop')
  return res.data
}

export async function scanNow(): Promise<any> {
  const res = await client.post('/scanner/scan-now')
  return res.data
}

export async function resetScanner(): Promise<any> {
  const res = await client.post('/scanner/reset')
  return res.data
}

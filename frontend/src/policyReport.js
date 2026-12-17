const OFFICIAL_HOSTS = new Set(['seller.ozon.ru', 'docs.ozon.ru', 'seller.wildberries.ru', 'dev.wildberries.ru'])

export function isOfficialPolicyUrl(value) {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && OFFICIAL_HOSTS.has(url.hostname) && !url.username && !url.password
  } catch { return false }
}

export function validatePolicyReport(value) {
  if (!value || value.schema !== 1 || !['pending', 'changes', 'no_change', 'error'].includes(value.status) || !Array.isArray(value.items) || !Array.isArray(value.coverage)) throw new Error('周报格式无效')
  if (value.status === 'pending') return value
  if (typeof value.period_start !== 'string' || typeof value.period_end !== 'string' || typeof value.generated_at !== 'string' || !value.generated_at) throw new Error('周报缺少检查时间')
  if (value.status === 'error') {
    if (typeof value.message !== 'string' || !value.message.trim()) throw new Error('周报缺少失败原因')
    return value
  }
  const covered = value.coverage.map(item => String(item).toLowerCase())
  if (!covered.some(item => item.includes('ozon')) || !covered.some(item => item.includes('wildberries') || item.includes('wb'))) throw new Error('周报来源覆盖不完整')
  if (value.status === 'no_change' && value.items.length) throw new Error('周报状态与内容不一致')
  if (value.status === 'changes' && !value.items.length) throw new Error('周报缺少变化条目')
  for (const item of value.items) {
    if (!item || !['Ozon', 'Wildberries'].includes(item.platform) || !['title', 'change', 'effective_date', 'impact', 'action'].every(key => typeof item[key] === 'string' && item[key].trim()) || !isOfficialPolicyUrl(item.source_url)) throw new Error('周报条目缺少官方依据')
  }
  return value
}

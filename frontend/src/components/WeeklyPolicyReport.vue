<script setup>
import {onMounted, ref} from 'vue'

const report = ref(null)
const error = ref('')
const loading = ref(true)
const REPORT_URL = 'https://raw.githubusercontent.com/Nancag/MHP/main/docs/policy/weekly/latest.json'
function official(url) {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' && ['seller.ozon.ru', 'docs.ozon.ru', 'seller.wildberries.ru', 'dev.wildberries.ru'].includes(parsed.hostname)
  } catch { return false }
}
async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const response = await fetch(REPORT_URL + '?t=' + Date.now(), {cache: 'no-store'})
    if (!response.ok) throw new Error('周报暂不可用')
    const value = await response.json()
    if (!['pending', 'changes', 'no_change', 'error'].includes(value.status) || !Array.isArray(value.items)) throw new Error('周报格式无效')
    report.value = value
  } catch (cause) { error.value = cause.message }
  finally { loading.value = false }
}
onMounted(refresh)
</script>

<template>
  <section class="weekly-policy">
    <div class="heading"><div><small>OZON · WILDBERRIES</small><h2>每周官方规则与运营政策</h2></div><button type="button" @click="refresh" :disabled="loading">刷新</button></div>
    <p>每周一北京时间 09:00 检查官方来源，优先关注商品主图、详情图、封面和上架要求。报告也会发送到指定邮箱。</p>
    <p v-if="loading">正在读取周报…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <template v-else-if="report">
      <p v-if="report.generated_at">整理时间：{{ report.generated_at }} · 检查区间：{{ report.period_start }} 至 {{ report.period_end }}</p>
      <p v-if="report.status === 'pending'">首次周报尚未生成。</p>
      <p v-else-if="report.status === 'error'" role="alert">本次检查未完成：{{ report.message || '请查看任务运行记录' }}</p>
      <p v-else-if="report.status === 'no_change'">本周没有发现对跨境卖家实际运营有重要影响的官方变化。</p>
      <ol v-else>
        <li v-for="(item, index) in report.items" :key="index">
          <h3>{{ item.platform }} · {{ item.title }}</h3>
          <p><strong>变化：</strong>{{ item.change }}</p>
          <p><strong>生效日期：</strong>{{ item.effective_date || '官方未明确；需持续确认' }}</p>
          <p><strong>实际影响：</strong>{{ item.impact }}</p>
          <p><strong>调整建议：</strong>{{ item.action }}</p>
          <a v-if="official(item.source_url)" :href="item.source_url" target="_blank" rel="noopener noreferrer">官方来源 ↗</a>
        </li>
      </ol>
      <p v-if="report.coverage?.length">核查来源：{{ report.coverage.join('、') }}</p>
      <p>请在执行前打开原文复核生效范围与具体类目。</p>
    </template>
  </section>
</template>

<style scoped>
.weekly-policy { border: 1px solid var(--line); border-radius: 16px; padding: 20px; background: var(--card); margin-bottom: 20px }
.heading { display: flex; justify-content: space-between; gap: 16px; align-items: start }
h2 { margin: 4px 0 12px }
ol { padding-left: 22px }
li { margin: 18px 0; padding-bottom: 14px; border-bottom: 1px solid var(--line) }
li:last-child { border-bottom: 0 }
h3 { margin: 0 0 10px }
p { line-height: 1.6 }
a { color: var(--accent, #306bc4) }
</style>

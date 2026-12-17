const assert = require('node:assert/strict')
const {pathToFileURL} = require('node:url')
const path = require('node:path')

async function main() {
  const {validatePolicyReport, isOfficialPolicyUrl} = await import(pathToFileURL(path.resolve(__dirname, '../frontend/src/policyReport.js')).href)
  const base = {schema: 1, status: 'no_change', period_start: '2026-12-14', period_end: '2026-12-20', generated_at: '2026-12-21T09:00:00+08:00', items: [], coverage: ['Ozon news', 'Wildberries rules'], message: ''}
  assert.equal(validatePolicyReport(base).status, 'no_change')
  assert.throws(() => validatePolicyReport({...base, coverage: ['Ozon news']}), /覆盖不完整/)
  assert.throws(() => validatePolicyReport({...base, items: [{title: 'x'}]}), /不一致/)
  assert.equal(isOfficialPolicyUrl('https://seller.ozon.ru/media/news'), true)
  assert.equal(isOfficialPolicyUrl('https://seller.ozon.ru.evil.example/news'), false)
  assert.equal(isOfficialPolicyUrl('javascript:alert(1)'), false)
  const item = {platform: 'Ozon', title: '主图规则', change: '变化', effective_date: '官方未明确', impact: '影响', action: '调整', source_url: 'https://docs.ozon.ru/global/products/requirements/media/image-requirements/'}
  assert.equal(validatePolicyReport({...base, status: 'changes', items: [item]}).items.length, 1)
  assert.throws(() => validatePolicyReport({...base, status: 'changes', items: [{...item, source_url: 'https://evil.example/'}]}), /官方依据/)
  assert.throws(() => validatePolicyReport({...base, status: 'error', message: ''}), /失败原因/)
  process.stdout.write('weekly policy report validation: ok\n')
}
main().catch(error => {console.error(error); process.exitCode = 1})

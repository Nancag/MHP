# 每周 Ozon / Wildberries 官方规则报告

MHP 的公开「平台规则周报」入口和 MKHP 调研页从 `docs/policy/weekly/latest.json` 显示最新报告。每周一北京时间 09:00 的 Codex 自动任务负责查阅官方来源、核对变化、写入报告并发送邮件。阿里云服务器已释放；本功能不依赖已释放的 ECS，也不需要在公开仓库保存邮箱密码或模型密钥。

报告只收录对跨境卖家实际运营有影响的官方变化，优先检查主图、详情图、封面、上架要求。每项必须说明变化、生效日期（原文未明确时直说）、实际影响、调整建议和直达官方原文的链接。建议只依据已核对原文，不猜测生效日期。没有重要变化时，`status` 为 `no_change`，`items` 为空且 `coverage` 必须涵盖两平台；任一关键来源检查失败时用 `error`，不得冒称无变化。每次报告应注明检查区间和已核查来源。

优先核查这些官方入口，并继续寻找当周新增的官方公告：

- [Ozon 卖家新闻](https://seller.ozon.ru/media/news)
- [Ozon 图片要求](https://docs.ozon.ru/global/products/requirements/media/image-requirements/)
- [Ozon 图片上传](https://docs.ozon.ru/global/products/upload/adding-content/images/)
- [Wildberries 卖家新闻说明](https://seller.wildberries.ru/instructions/ru/ru/material/portal-news)
- [Wildberries 商品图片规则](https://seller.wildberries.ru/instructions/ru/am/material/item-photo-rules-recommendations-and-common-mistakes)
- [Wildberries 创建商品卡片](https://seller.wildberries.ru/instructions/ru/ru/material/how-to-create-card)

`latest.json` 是公开的、仅含平台官方规则的摘要，不能写入卖家账户数据、邮箱地址或凭据。定时任务的邮件收件人保存在任务设置中。更换仓库所有者或默认分支时同步修改 `frontend/src/components/WeeklyPolicyReport.vue` 的报告地址。

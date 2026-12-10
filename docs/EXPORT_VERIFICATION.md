# 导出文件实际渲染核验

日期：2026-12-08。使用当前代码生成虚构降价案例：299元降为279元，销量10000件，单位变动成本180元，固定费用600000元，额外费用为0。

| 文件 | 实际检查 |
| --- | --- |
| `output/verification/demo-decision.pdf` | Poppler渲染5页；逐页查看全部页面，中文清晰，表头续页，无文字或表格截断，页码正常 |
| `output/verification/demo-decision.docx` | 文档渲染器生成5页；逐页查看全部页面，中文字体、表格和图像可见；未用原生Microsoft Word打开 |
| `output/verification/demo-chart.png` | 实际打开1400×620图像，基准590000与当前390000标签完整 |
| `output/verification/demo-chart.svg` | 结构与数值自动校验；内嵌图表使用同一份计算结果 |

PDF页图：`output/verification/release-pdf-page-1.png` 至 `release-pdf-page-5.png`。
Word页图：`output/verification/release-docx-render/page-1.png` 至 `page-5.png`。

人工可视核对数字：月经营利润590,000→390,000；变化-200,000；目标销量12,021；多售2,021；增长20.21%；方案表盈亏平衡5,043与6,061。财务样例单列基准2025-12，与降价假设不是同一张实际财报；净利润与经营利润区别明确。

自动化另外覆盖：缺字段、负贡献、来源引用、敏感字段过滤、中文字体与图片嵌入、最新参数驱动导出、来源链接结构。真实财报长链接、任意长篇模型报告和不同Office版本的版式仍需在实际使用时复核。

字体随项目包含 Noto Sans SC 及 SIL OFL 授权，不依赖浏览器在线下载字体。

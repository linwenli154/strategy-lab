# Strategy Lab 2.2 实际导出文件验收

验收日期：2026-12-11（Asia/Shanghai）。对应需求：T02 降价案例、T15 报告导出，以及 T11 中导出文件不包含密钥的检查。

## 结论与边界

本次实际下载的 PDF 与 DOCX 均通过内容核对、独立数值复算和逐页渲染检查。两份报告各 5 页，共实际查看 10 页；未见中文缺字、内容截断、表格越界、图表遗漏或数值不一致。PDF 最后一页内容较少，属于非阻断的分页美观问题。

这是本地界面“星衡消费电子（虚构企业）”降价 20 元场景的真实文件导出测试。报告使用实际程序计算，但没有调用外部 AI 或联网检索；报告正文也作出了相同披露。它不能替代四川长虹真实企业研究、外部引用可追溯性或其他模块全部导出的验收。

DOCX 通过项目工具环境中的 LibreOffice Writer 实际打开、转换为 PDF 并逐页查看，**没有使用原生 Microsoft Word 应用**，不能据此宣称已完成 Word 真机兼容性测试。正文、公式文本与表格在 DOCX 中可编辑；利润对比图是嵌入 PNG，不是可编辑数据系列的 Word 原生图表。

## 文件来源与完整性

原始文件来自主执行代理在本地网站完成场景操作后点击下载：

- `/Users/l/Downloads/Strategy-Lab-决策报告 (1).pdf`
- `/Users/l/Downloads/Strategy-Lab-决策报告 (1).docx`

本验收复制并检查了这两个文件，没有重新调用报告生成器替换下载文件，也没有修改业务代码。原文件的生成时间为 2026-12-11 14:06（Asia/Shanghai）。

| 格式 | 保留的实际文件 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| PDF | [downloaded-price-reduction-20.pdf](../output/verification/v22/export-review/downloaded-price-reduction-20.pdf) | 126934 | `099c7138decef471b550637ac48422a6930dc0c6f3524e060b465c120fd93b3e` |
| DOCX | [downloaded-price-reduction-20.docx](../output/verification/v22/export-review/downloaded-price-reduction-20.docx) | 6392144 | `8285f70126a4d23fd74f4376bc124dcaf645f2b335470345216c9bf0a9be7350` |

项目编号 `526cf30feda8`，数据版本 `1`。元数据作者为 `Strategy Lab`，没有个人作者名；DOCX 最后修改者为空。

## 数值与页面结果一致性

主执行代理交接的页面结果为“降价 20 元 → 390000 / 6061 / 12021 / 20.21%”。本验收从两个实际下载文件分别抽取文本、查看方案表和图表，再用独立 Decimal 运算复算，没有把报告生成函数的结果作为唯一判断依据。

输入：基准售价 299 元/件，当前售价 279 元/件，月销量 10000 件，单位变动成本 180 元/件，月固定费用 600000 元，额外费用为 0。

| 项目 | 独立计算 | PDF | DOCX |
| --- | --- | --- | --- |
| 基准月经营利润 | `(299 − 180) × 10000 − 600000 = 590000` | 590,000 | 590,000 |
| 降价后的月经营利润 | `(279 − 180) × 10000 − 600000 = 390000` | 390,000 | 390,000 |
| 经营利润变化 | `390000 − 590000 = −200000` | −200,000 | −200,000 |
| 当前盈亏平衡销量 | `ceil(600000 ÷ 99) = 6061` | 6,061 | 6,061 |
| 维持基准利润所需销量 | `ceil((590000 + 600000) ÷ 99) = 12021` | 12,021 | 12,021 |
| 增长比例 | `(12021 ÷ 10000 − 1) × 100% = 20.21%` | 20.21% | 20.21% |

另查整件销量边界：12020 件对应利润 589980 元，低于基准 590000 元；12021 件对应利润 590079 元，满足门槛。因此向上取整结果正确。

两份文件均保留 SC-01 至 SC-05 的公式、输入记录、方案比较和费用口径。财务诊断使用基准数据，战略方案对比另列当前降价情景；报告明确说明经营利润与样例税后净利润不可混用，也明确“维持原利润所需销量”是条件测算门槛，不能解读为需求预测。

## 图表与实际分页检查

PDF 第 4 页和 DOCX 第 4 页均显示月经营利润柱状图：基准 590,000 元，当前 390,000 元。图内标题、单位、标签和条件测算说明可读，条形相对高度与数值一致。

两种格式内的嵌入图像均为 1400 × 620 RGB；解码像素完全一致。像素 SHA-256：`6cf02672e0fc5e112fbb7715ad379d7839ac4ad71da06807f94ec7086cf1fe85`。保留了 [DOCX 图表](../output/verification/v22/export-review/docx-chart-1.png) 与 [PDF 图表](../output/verification/v22/export-review/pdf-chart-page-4-1.png)。这验证了两个报告里的图表，不等同于单独 SVG 下载路径的浏览器验收。

| 页码 | PDF 实际查看结果 | DOCX 经 LibreOffice 渲染后实际查看结果 |
| --- | --- | --- |
| 1 | 标题、虚构案例声明、执行摘要、财务诊断清晰；表格在页内。 | 标题、摘要、数据口径清晰；可读中文与财务表。 |
| 2 | 财务表续页重复表头；输入记录表开始，未截行。 | 财务表续页重复表头；输入记录表开始；页脚无重叠。 |
| 3 | 输入表续页、核心问题、299→279 的完整方案比较表。 | 输入表续页、核心问题与方案比较表完整；关键结果一致。 |
| 4 | 利润图、SC-01–SC-05、建议、KPI、风险、来源说明完整；长公式正常换行。 | 利润图、SC-01–SC-05、建议与 KPI 完整；公式正常换行。 |
| 5 | 预设内容、无实际模型/联网来源、程序计算、人工假设声明完整；留白较多。 | 风险、无外部来源说明、分析过程声明完整。 |

所有页面均有正确页码。PDF 页面图像为 `pdf-page-1.png` 至 `pdf-page-5.png`；DOCX 页面图像为 `docx-render/page-1.png` 至 `page-5.png`，均在 [证据目录](../output/verification/v22/export-review/) 中。

## 结构、来源与脱敏

- DOCX 包内存在 42 个正文段落、3 张原生表格、1 张嵌入图像和嵌入中文字体。3 张表均配置重复表头；精确 XML 元素检查未发现修订插入或删除记录。
- DOCX 渲染后的 PDF 再次抽取文本，390,000、590,000、6,061、12,021、20.21% 与 SC-01–SC-05 全部保留。
- 案例在执行摘要和结尾明确标注“全部企业、市场与财务数据均为虚构”“未调用外部模型或联网服务”“实际模型：无。联网来源：无”。参考资料章节正确披露没有外部来源；未生成假引用。
- PDF 抽取文本、DOCX 全部 XML 和关系文件的凭据模式扫描未命中 `sk-`、`tvly-`、Bearer 令牌或密钥/密码赋值等模式。DOCX 没有外部关系链接，检查文件未发现凭据或用户个人密钥。此结论限于这两份实际文件；不应扩展为对所有未来导出输入的安全保证。

## 测试方式与复核材料

- PDF：使用 bundled Poppler `pdftoppm` 渲染为 PNG，逐页实际查看；使用 `pypdf` 提取文本与元数据。
- DOCX：使用 documents 技能中的 `render_docx.py` 调用 bundled LibreOffice Writer 转换并渲染，逐页实际查看；使用 DOCX XML 和 ZIP 结构检查表格、字体、图表、修订与关系。
- 内容证据：[export-content-verification.json](../output/verification/v22/export-review/export-content-verification.json)。
- 文件清单：[file-manifest.json](../output/verification/v22/export-review/file-manifest.json)。
- 文本证据：[PDF](../output/verification/v22/export-review/pdf-extracted.txt)、[DOCX](../output/verification/v22/export-review/docx-extracted.txt)、[DOCX 渲染后](../output/verification/v22/export-review/docx-render-extracted.txt)。
- 补充结构检查脚本：[verify_downloaded_exports.py](../output/verification/v22/export-review/verify_downloaded_exports.py)。实际运行通过，输出为 5 页、0 个修订元素、数值与公式检查通过；不发出 API 调用，不重新生成源报告。

验收记录不使用本地单元测试或模拟 AI 响应来冒充本次文件实物检查。本轮没有修改导出实现；发现的 PDF 尾页留白问题已反馈主执行代理。

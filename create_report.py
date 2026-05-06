from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

wb = Workbook()

# Define styles
header_font = Font(bold=True, color='FFFFFF', size=12)
header_fill = PatternFill('solid', fgColor='2F5496')
subheader_font = Font(bold=True, size=11)
subheader_fill = PatternFill('solid', fgColor='D6DCE4')
light_fill = PatternFill('solid', fgColor='E2EFDA')
warning_fill = PatternFill('solid', fgColor='FCE4D6')
thin_border = Border(
    left=Side(style='thin'),
    right=Side(style='thin'),
    top=Side(style='thin'),
    bottom=Side(style='thin')
)

def set_cell(ws, row, col, value, font=None, fill=None, alignment=None, border=None):
    cell = ws.cell(row=row, column=col, value=value)
    if font:
        cell.font = font
    if fill:
        cell.fill = fill
    if alignment:
        cell.alignment = alignment
    if border:
        cell.border = border
    return cell

# ========== Sheet 1: 概述 ==========
ws1 = wb.active
ws1.title = '概述'

ws1.column_dimensions['A'].width = 25
ws1.column_dimensions['B'].width = 35
ws1.column_dimensions['C'].width = 35
ws1.column_dimensions['D'].width = 35

# Title
ws1.merge_cells('A1:D1')
set_cell(ws1, 1, 1, '知识库技术深度研究：RAG vs GraphRAG vs LLM Wiki', 
         Font(bold=True, size=16, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))
ws1.row_dimensions[1].height = 30

# Headers
headers = ['维度', '基础RAG / Advanced RAG', 'GraphRAG', 'LLM Wiki']
for col, h in enumerate(headers, 1):
    set_cell(ws1, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

# Data
data = [
    ['核心定位', '检索增强生成', '图增强检索', '知识累积系统'],
    ['提出时间', '2020年 (Meta)', '2024年2月 (微软)', '2025年 (Karpathy)'],
    ['知识表示', '文本块(Chunk) + 向量', '实体-关系图谱', '结构化Markdown'],
    ['检索机制', '向量相似度 + BM25', '图遍历 + 社区摘要', '索引读取 + 页面综合'],
    ['多跳推理', '❌ 弱', '✅ 强', '✅ 强'],
    ['全局理解', '❌ 无', '✅ 社区摘要', '✅ 索引全覆盖'],
    ['知识累积', '❌ 每次重推导', '❌ 每次重推导', '✅ 永久沉淀'],
    ['实现难度', '低', '高', '中'],
    ['适用规模', '千-万级文档', '万级文档', '十-百级源（深度）'],
]

for row_idx, row_data in enumerate(data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        set_cell(ws1, row_idx, col_idx, value, None, fill, Alignment(vertical='center', wrap_text=True))

# ========== Sheet 2: 演进历史 ==========
ws2 = wb.create_sheet('演进历史')

ws2.column_dimensions['A'].width = 18
ws2.column_dimensions['B'].width = 30
ws2.column_dimensions['C'].width = 55

ws2.merge_cells('A1:C1')
set_cell(ws2, 1, 1, '技术演进时间线', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))
ws2.row_dimensions[1].height = 25

headers2 = ['时间', '阶段', '关键里程碑']
for col, h in enumerate(headers2, 1):
    set_cell(ws2, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

history_data = [
    ['2020', 'RAG概念提出', 'Meta研究院发布论文《Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks》，首次提出RAG概念，将检索系统与大语言模型结合'],
    ['2021-2022', 'RAG基础架构确立', '向量检索+生成的经典三阶段流程确立，成为企业知识库问答的主流方案'],
    ['2023', 'Advanced RAG兴起', '混合检索(BM25+向量)、重排序、查询变换等技术成熟，RAG性能大幅提升'],
    ['2024.02', 'GraphRAG发布', '微软研究院发布GraphRAG，通过知识图谱增强关系推理和全局理解能力'],
    ['2024.09', 'GraphRAG Auto-tuning', 'GraphRAG引入自动调优功能，快速适应新领域'],
    ['2024.11', 'LazyGraphRAG', '微软发布LazyGraphRAG，优化质量和成本平衡'],
    ['2025', 'LLM Wiki范式', 'Andrej Karpathy提出LLM Wiki，开创"知识累积"新范式，强调Wiki作为知识编译层的价值'],
    ['2025-2026', 'Agentic RAG', 'Self-RAG、CRAG等自评估RAG技术兴起，RAG向自主智能体方向演进'],
    ['2026', '混合架构成为主流', 'RAG+GraphRAG+LLM Wiki组合方案涌现，企业知识库进入融合时代'],
]

for row_idx, row_data in enumerate(history_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        set_cell(ws2, row_idx, col_idx, value, None, fill, Alignment(vertical='center', wrap_text=True))

# ========== Sheet 3: 架构对比 ==========
ws3 = wb.create_sheet('架构对比')

ws3.column_dimensions['A'].width = 22
ws3.column_dimensions['B'].width = 35
ws3.column_dimensions['C'].width = 35
ws3.column_dimensions['D'].width = 35

ws3.merge_cells('A1:D1')
set_cell(ws3, 1, 1, '技术架构详细对比', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))

headers3 = ['架构维度', '基础RAG / Advanced RAG', 'GraphRAG', 'LLM Wiki']
for col, h in enumerate(headers3, 1):
    set_cell(ws3, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

arch_data = [
    ['知识表示形式', '分散的文本块(Chunk)', '实体-关系-属性的图结构', '结构化Markdown文档集合'],
    ['组织方式', '块独立，检索时临时关联', '节点+边+社区层次结构', '页面+Wiki链接+元数据'],
    ['索引结构', '向量数据库(Chroma/Pinecone)', '图数据库(Neo4j) + 向量库', '文件系统Markdown + 轻量索引'],
    ['检索流程', '问题→Embedding→向量相似度→Top-K', '实体识别→N-hop图遍历/社区查询→子图', '索引读取→相关页面读取→内容综合'],
    ['查询变换', '多查询扩展/HyDE/查询分解', '实体链接/Cypher查询', '无（直接读取预编译内容）'],
    ['上下文处理', 'Rerank+上下文压缩', '子图+文档组合', 'Wiki页面直接引用'],
    ['硬件依赖', '向量数据库、Embedding模型', '图数据库、Embedding模型', '本地文件系统即可'],
    ['运维复杂度', '中（向量库管理）', '高（图库+LLM三元组提取）', '低（文件系统）'],
]

for row_idx, row_data in enumerate(arch_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        set_cell(ws3, row_idx, col_idx, value, None, fill, Alignment(vertical='top', wrap_text=True))

# ========== Sheet 4: 优缺点分析 ==========
ws4 = wb.create_sheet('优缺点分析')

ws4.column_dimensions['A'].width = 20
ws4.column_dimensions['B'].width = 45
ws4.column_dimensions['C'].width = 45

ws4.merge_cells('A1:C1')
set_cell(ws4, 1, 1, '三种技术优缺点详细分析', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))

headers4 = ['技术', '优势', '劣势/挑战']
for col, h in enumerate(headers4, 1):
    set_cell(ws4, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

pros_cons_data = [
    ['RAG / Advanced RAG', 
     '• 实现门槛低，工具链成熟\n• 实现成本低，适合快速启动\n• 灵活性高，适配任意文档\n• 高并发查询效率高\n• 强制引用使答案可验证',
     '• 检索是天花板，检索错误导致答案错误\n• Chunk边界任意，信息碎片化\n• 复杂推理能力有限\n• 每次查询重复推理，计算成本浪费\n• 知识无法累积复用'],
    ['GraphRAG', 
     '• 多跳推理自然（A→B→C关系链）\n• 关系型问题回答准确\n• 全局理解能力强（社区摘要）\n• 可解释性好（图查询路径透明）\n• 结构化知识便于维护',
     '• 索引成本高（LLM三元组提取）\n• Schema设计复杂，需领域专家\n• 实体识别/消歧准确性挑战\n• 运维成本高（需要图数据库）\n• 同义词/多义词处理困难'],
    ['LLM Wiki', 
     '• 知识累积效应（交叉引用随时间丰富）\n• 人类可读，可直接审核\n• 矛盾冲突被明确标记\n• 长期查询成本递减\n• 人类与LLM分工清晰\n• 质量可审计，可版本控制',
     '• 首次建立复杂度高\n• 幻觉污染风险（错误永久保存）\n• Schema漂移风险（格式一致性下降）\n• 大规模时token成本高\n• 依赖用户策展投入\n• 多用户/权限分离不自然'],
]

for row_idx, row_data in enumerate(pros_cons_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        set_cell(ws4, row_idx, col_idx, value, None, fill, Alignment(vertical='top', wrap_text=True))
    ws4.row_dimensions[row_idx].height = 100

# ========== Sheet 5: 未来趋势 ==========
ws5 = wb.create_sheet('未来趋势')

ws5.column_dimensions['A'].width = 20
ws5.column_dimensions['B'].width = 50
ws5.column_dimensions['C'].width = 30

ws5.merge_cells('A1:C1')
set_cell(ws5, 1, 1, '2026年技术发展趋势', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))

headers5 = ['趋势方向', '核心内容', '影响程度']
for col, h in enumerate(headers5, 1):
    set_cell(ws5, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

trend_data = [
    ['技术融合', 'RAG+GraphRAG+LLM Wiki组合方案成为主流，各自发挥优势', '高'],
    ['Agentic RAG', 'Self-RAG/CRAG等自评估RAG让模型学会判断何时检索、如何修正', '高'],
    ['多模态RAG', '支持图像、表格、图表、PDF等多模态内容检索（ColPali等）', '中高'],
    ['小模型+RAG', '7B-13B开源模型配合RAG可匹敌GPT-4，成本/隐私优势', '中'],
    ['自适应检索', '根据上下文自动调整检索策略，无需人工配置', '中'],
    ['端侧部署', '移动设备/IoT场景的紧凑RAG方案（量化、蒸馏技术）', '中低'],
    ['垂直领域深化', '医疗/法律/金融等专业领域的专门优化', '高'],
    ['知识内化', 'LLM Wiki作为高质量微调数据，个性化数字孪生', '中'],
]

for row_idx, row_data in enumerate(trend_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        align = Alignment(horizontal='center', vertical='center') if col_idx == 3 else Alignment(vertical='center', wrap_text=True)
        set_cell(ws5, row_idx, col_idx, value, None, fill, align)

# ========== Sheet 6: 选型推荐 ==========
ws6 = wb.create_sheet('选型推荐')

ws6.column_dimensions['A'].width = 25
ws6.column_dimensions['B'].width = 25
ws6.column_dimensions['C'].width = 45

ws6.merge_cells('A1:C1')
set_cell(ws6, 1, 1, '分场景技术选型推荐', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))

headers6 = ['场景', '推荐方案', '理由']
for col, h in enumerate(headers6, 1):
    set_cell(ws6, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

scenario_data = [
    ['企业内部文档问答\n（通用场景）', 
     'Advanced RAG → \n逐步引入GraphRAG',
     '快速验证核心价值，运营中统计关系型问题占比，达到30-50%时引入GraphRAG补充'],
    ['基金研究报告分析\n（知识累积型）', 
     'LLM Wiki为核心\n+RAG补充',
     '跨时间/跨公司/跨行业的知识积累是核心价值，LLM Wiki累积特性天然匹配'],
    ['个人知识管理\n研究助手', 
     'LLM Wiki主力\n+轻量RAG',
     'Karpathy验证的可行模式，百页内无需向量检索，知识累积价值随时间增长'],
    ['大规模语料库\n一次性查询', 
     'Advanced RAG',
     '索引成本摊销低，知识无需长期积累，高并发效率优先'],
    ['关系密集型问答\n（多跳推理）', 
     'GraphRAG为主\n+Advanced RAG补充',
     '实体关系网络是查询核心，图遍历和多跳推理能力决定体验'],
    ['实时变化数据\n（股价/日志）', 
     'RAG / Tool Calling',
     '数据新鲜度要求高，编译跟不上变化，实时检索/工具调用更合适'],
    ['合规审计场景', 
     'LLM Wiki',
     '完整知识演化记录，版本控制+可追溯性强'],
]

for row_idx, row_data in enumerate(scenario_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        fill = light_fill if row_idx % 2 == 0 else None
        set_cell(ws6, row_idx, col_idx, value, None, fill, Alignment(vertical='top', wrap_text=True))
    ws6.row_dimensions[row_idx].height = 55

# ========== Sheet 7: 决策矩阵 ==========
ws7 = wb.create_sheet('决策矩阵')

ws7.column_dimensions['A'].width = 20
ws7.column_dimensions['B'].width = 15
ws7.column_dimensions['C'].width = 15
ws7.column_dimensions['D'].width = 15

ws7.merge_cells('A1:D1')
set_cell(ws7, 1, 1, '快速决策矩阵（满分5分）', Font(bold=True, size=14, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))

headers7 = ['评估维度', 'RAG', 'GraphRAG', 'LLM Wiki']
for col, h in enumerate(headers7, 1):
    set_cell(ws7, 3, col, h, header_font, header_fill, Alignment(horizontal='center', vertical='center'))

matrix_data = [
    ['启动速度', 5, 2, 3],
    ['实现成本', 5, 2, 3],
    ['多跳推理能力', 2, 5, 4],
    ['全局理解能力', 2, 4, 5],
    ['知识累积价值', 1, 2, 5],
    ['长期运营成本', 3, 2, 4],
    ['可审计性', 4, 4, 5],
    ['复杂推理', 3, 5, 4],
    ['大规模扩展', 5, 4, 2],
    ['人类可读性', 2, 3, 5],
    ['综合评分', '=SUM(B4:B13)', '=SUM(C4:C13)', '=SUM(D4:D13)'],
]

for row_idx, row_data in enumerate(matrix_data, 4):
    for col_idx, value in enumerate(row_data, 1):
        if row_idx == 14:  # Summary row
            set_cell(ws7, row_idx, col_idx, value, Font(bold=True, size=12), 
                    PatternFill('solid', fgColor='FFD966'), Alignment(horizontal='center', vertical='center'))
        else:
            fill = light_fill if row_idx % 2 == 0 else None
            if col_idx == 1:
                set_cell(ws7, row_idx, col_idx, value, None, fill, Alignment(vertical='center'))
            else:
                # Color code based on score
                if isinstance(value, int):
                    if value >= 4:
                        score_fill = PatternFill('solid', fgColor='C6EFCE')  # Green
                    elif value >= 3:
                        score_fill = PatternFill('solid', fgColor='FFEB9C')  # Yellow
                    else:
                        score_fill = PatternFill('solid', fgColor='FFC7CE')  # Red
                    set_cell(ws7, row_idx, col_idx, value, Font(bold=True), score_fill, Alignment(horizontal='center', vertical='center'))

# ========== Sheet 8: 最终推荐 ==========
ws8 = wb.create_sheet('最终推荐')

ws8.column_dimensions['A'].width = 60

ws8.merge_cells('A1:A1')
set_cell(ws8, 1, 1, '🎯 最终推荐：最有前景的知识库技术方向', Font(bold=True, size=16, color='2F5496'), header_fill,
         Alignment(horizontal='center', vertical='center'))
ws8.row_dimensions[1].height = 30

recommendation_text = """
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃                                                                                                  ┃
┃   🥇 首选推荐：LLM Wiki 范式                                                                    ┃
┃                                                                                                  ┃
┃   核心理由：                                                                                      ┃
┃                                                                                                  ┃
┃   1️⃣ 价值累积而非边际递减                                                                       ┃
┃      RAG优化检索效率，收益边际递减；LLM Wiki优化知识累积，收益随时间增长                          ┃
┃                                                                                                  ┃
┃   2️⃣ 解决深层痛点                                                                               ┃
┃      企业知识管理核心痛点从"找不到"转向"碎片化难整合"，LLM Wiki直接针对这一痛点                   ┃
┃                                                                                                  ┃
┃   3️⃣ 与其他技术良好互补                                                                         ┃
┃      Wiki可作为RAG高质量知识源，GraphRAG可作为Wiki内部组织方式，选型风险低                        ┃
┃                                                                                                  ┃
┃   4️⃣ 大模型能力持续提升                                                                         ┃
┃      LLM承担维护工作成为可能，Wiki是将这种能力转化为可持续资产的设计                              ┃
┃                                                                                                  ┃
┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛

⚠️ 适用前提条件：
• 组织准备好投入前期设计精力
• 建立明确的Schema规范和维护机制
• 团队有知识管理意愿和长期运营投入
• 如缺乏上述条件，Advanced RAG仍是更务实的选择

📋 推荐实施路径：
Step 1: Advanced RAG PoC（1-2周）→ 验证核心价值
Step 2: 建立评估集和监控 → 量化问题类型分布
Step 3: 当关系型问题占比30-50%时 → 引入GraphRAG
Step 4: 核心知识领域 → 逐步迁移到LLM Wiki
Step 5: Wiki作为RAG知识源 → 实现融合架构

📊 本报告研究结论：
技术融合是2026年知识库发展的主旋律。RAG、GraphRAG、LLM Wiki分别代表"智能检索"、
"关系推理"、"知识累积"三个维度的能力。三者并非替代关系，而是互补组合。
"LLM Wiki + RAG" 的融合方案可能是企业知识库系统的实际终点。
"""

ws8.merge_cells('A2:A2')
cell = ws8.cell(row=2, column=1, value=recommendation_text.strip())
cell.alignment = Alignment(vertical='top', wrap_text=True)
ws8.row_dimensions[2].height = 400

# Save workbook
output_path = '/Users/amonmiao/Documents/virtual_env/定期报告数字员工/output/知识库技术深度研究报告_RAG_vs_GraphRAG_vs_LLM_Wiki.xlsx'
wb.save(output_path)
print(f'Report saved to: {output_path}')

/**
 * 审核工作台 Mock 数据
 * 当后端不可用时提供离线演示数据
 */
import type { Ref } from 'vue'

export interface MockDataConfig {
  reportId: Ref<string>
}

export function loadMockData(auditStore: any, reportId: Ref<string>) {
  auditStore.report = {
    id: '550e8400-e29b-41d4-a716-446655440000',
    fund: { id: '1', code: '000001', name: '华夏成长混合', type: '主动权益', manager: '王明' },
    reportType: '季报',
    periodEnd: '2026-03-31',
    status: '审核中',
    version: '初稿',
    fileUrl: null,
    documentTree: [
      { id: 'sec1', title: '一、重要提示', level: 1, pageNumber: 1, children: [] },
      { id: 'sec2', title: '二、基金简介', level: 1, pageNumber: 2, children: [
        { id: 'sec2.1', title: '2.1 基金基本情况', level: 2, pageNumber: 2, children: [] },
        { id: 'sec2.2', title: '2.2 基金产品说明', level: 2, pageNumber: 3, children: [] },
      ]},
      { id: 'sec3', title: '三、主要财务指标和基金净值表现', level: 1, pageNumber: 5, children: [
        { id: 'sec3.1', title: '3.1 主要会计数据和财务指标', level: 2, pageNumber: 5, children: [] },
        { id: 'sec3.2', title: '3.2 基金净值表现', level: 2, pageNumber: 6, children: [] },
      ]},
      { id: 'sec4', title: '四、管理人报告', level: 1, pageNumber: 7, children: [
        { id: 'sec4.1', title: '4.1 基金管理人及基金经理情况', level: 2, pageNumber: 7, children: [] },
        { id: 'sec4.2', title: '4.2 管理人对报告期内基金运作的说明', level: 2, pageNumber: 8, children: [] },
      ]},
      { id: 'sec5', title: '五、投资组合报告', level: 1, pageNumber: 9, children: [
        { id: 'sec5.1', title: '5.1 报告期末基金资产组合情况', level: 2, pageNumber: 9, children: [] },
        { id: 'sec5.2', title: '5.2 报告期末按行业分类的股票投资组合', level: 2, pageNumber: 10, children: [] },
        { id: 'sec5.3', title: '5.3 报告期末前十大股票投资明细', level: 2, pageNumber: 12, children: [] },
        { id: 'sec5.4', title: '5.4 报告期末基金债券投资组合', level: 2, pageNumber: 13, children: [] },
      ]},
      { id: 'sec6', title: '六、开放式基金份额变动', level: 1, pageNumber: 15, children: [] },
      { id: 'sec7', title: '七、基金份额持有人信息', level: 1, pageNumber: 16, children: [] },
    ],
    issueSummary: { danger: 2, warning: 5, info: 3, skip: 1 },
    createdAt: '2026-04-28T10:30:00+08:00',
  }
  auditStore.documentTree = auditStore.report!.documentTree
  auditStore.contentHtml = `
    <div class="doc-section" data-node-id="sec1">
      <h4>一、重要提示</h4>
      <p>基金管理人的董事会及董事保证本报告所载资料不存在虚假记载、误导性陈述或重大遗漏，并对其内容的真实性、准确性和完整性承担个别及连带责任。</p>
      <p class="highlight-info" data-issue-ids="ISS-003">基金托管人中国工商银行股份有限公司根据本基金合同规定，于2026年4月25日复核了本报告中的财务指标、净值表现和投资组合报告等内容，保证复核内容不存在虚假记载、误导性陈述或者重大遗漏。</p>
      <p>基金管理人承诺以诚实信用、勤勉尽责的原则管理和运用基金资产，但不保证基金一定盈利。</p>
      <p>本报告期自2026年1月1日起至3月31日止。</p>
    </div>

    <div class="doc-section" data-node-id="sec2">
      <h4>二、基金简介</h4>

      <div data-node-id="sec2.1">
        <h4>2.1 基金基本情况</h4>
        <table class="doc-table">
          <tbody>
            <tr><td>基金名称</td><td>华夏成长混合型证券投资基金</td></tr>
            <tr><td>基金代码</td><td>000001</td></tr>
            <tr><td>基金运作方式</td><td>契约型开放式</td></tr>
            <tr><td>基金合同生效日</td><td>2005年1月6日</td></tr>
            <tr><td>报告期末基金份额总额</td><td>318,256,789.12份</td></tr>
          </tbody>
        </table>
      </div>

      <div data-node-id="sec2.2">
        <h4>2.2 基金产品说明</h4>
        <table class="doc-table">
          <tbody>
            <tr><td>投资目标</td><td>追求资本长期增值</td></tr>
            <tr><td>投资策略</td><td>精选个股、主动管理</td></tr>
            <tr><td>业绩比较基准</td><td>沪深300指数×80%+中证全债指数×20%</td></tr>
            <tr><td>风险收益特征</td><td>较高风险、较高收益</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="doc-section" data-node-id="sec3">
      <h4>三、主要财务指标和基金净值表现</h4>

      <div data-node-id="sec3.1">
        <h4>3.1 主要会计数据和财务指标</h4>
        <table class="doc-table">
          <thead><tr><th>项目</th><th>金额（元）</th></tr></thead>
          <tbody>
            <tr><td>本期利润</td><td>79,012,345.67</td></tr>
            <tr><td>本期已实现收益</td><td>45,678,901.23</td></tr>
            <tr><td>期末可供分配利润</td><td>156,789,012.34</td></tr>
            <tr><td>期末基金资产净值</td><td>392,423,456.78</td></tr>
            <tr><td>期末基金份额净值</td><td>1.234元</td></tr>
          </tbody>
        </table>
      </div>

      <div data-node-id="sec3.2">
        <h4>3.2 基金净值表现</h4>
        <p class="highlight-danger" data-issue-ids="ISS-001">本报告期份额净值增长率为 25.03%，同期业绩比较基准收益率为 18.56%。</p>
        <table class="doc-table">
          <thead><tr><th>阶段</th><th>净值增长率①</th><th>业绩比较基准收益率②</th><th>①-②</th></tr></thead>
          <tbody>
            <tr><td>过去三个月</td><td>25.03%</td><td>18.56%</td><td>6.47%</td></tr>
            <tr><td>过去六个月</td><td>32.15%</td><td>24.78%</td><td>7.37%</td></tr>
            <tr><td>过去一年</td><td>45.67%</td><td>38.90%</td><td>6.77%</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="doc-section" data-node-id="sec4">
      <h4>四、管理人报告</h4>

      <div data-node-id="sec4.1">
        <h4>4.1 基金管理人及基金经理情况</h4>
        <p>本基金基金经理为王明先生，金融学硕士，12年证券从业经验。曾任某证券公司研究员，2018年加入华夏基金管理有限公司。</p>
      </div>

      <div data-node-id="sec4.2">
        <h4>4.2 管理人对报告期内基金运作的说明</h4>
        <p>报告期内，本基金管理人严格遵守《中华人民共和国证券投资基金法》等有关法律法规及基金合同的规定，本着诚实信用、勤勉尽责的原则管理和运用基金资产，在严格控制风险的前提下为基金份额持有人谋求最大利益。</p>
        <p>本基金投资运作符合法律法规和基金合同的规定，无损害基金份额持有人利益的行为。</p>
      </div>
    </div>

    <div class="doc-section" data-node-id="sec5">
      <h4>五、投资组合报告</h4>

      <div data-node-id="sec5.1">
        <h4>5.1 报告期末基金资产组合情况</h4>
        <table class="doc-table">
          <thead><tr><th>序号</th><th>项目</th><th>金额（元）</th><th>占基金总资产的比例(%)</th></tr></thead>
          <tbody>
            <tr><td>1</td><td>权益投资</td><td>350,123,456.78</td><td>89.23</td></tr>
            <tr><td>2</td><td>固定收益投资</td><td>18,500,000.00</td><td>4.71</td></tr>
            <tr><td>3</td><td>买入返售金融资产</td><td>—</td><td>—</td></tr>
            <tr><td>4</td><td>银行存款和结算备付金合计</td><td>15,200,000.00</td><td>3.87</td></tr>
            <tr><td>5</td><td>其他各项资产</td><td>8,600,000.00</td><td>2.19</td></tr>
            <tr><td colspan="2"><strong>合计</strong></td><td><strong>392,423,456.78</strong></td><td><strong>100.00</strong></td></tr>
          </tbody>
        </table>
      </div>

      <div data-node-id="sec5.2">
        <h4>5.2 报告期末按行业分类的股票投资组合</h4>
        <p>报告期末按行业分类的境内股票投资组合如下：</p>
        <table class="doc-table">
          <thead><tr><th>行业类别</th><th>公允价值（元）</th><th>占基金资产净值比例</th></tr></thead>
          <tbody>
            <tr><td>制造业</td><td class="highlight-warning" data-issue-ids="ISS-002">123,456,789.00</td><td>35.20%</td></tr>
            <tr><td>信息技术</td><td>89,012,345.00</td><td>25.38%</td></tr>
            <tr><td>金融业</td><td>56,789,012.00</td><td>16.19%</td></tr>
            <tr><td>医疗健康</td><td>45,678,901.00</td><td>13.02%</td></tr>
            <tr><td>能源</td><td>35,186,409.78</td><td>10.03%</td></tr>
          </tbody>
        </table>
      </div>

      <div data-node-id="sec5.3">
        <h4>5.3 报告期末前十大股票投资明细</h4>
        <table class="doc-table">
          <thead><tr><th>序号</th><th>股票代码</th><th>股票名称</th><th>数量(股)</th><th>公允价值(元)</th><th>占基金资产净值比例(%)</th></tr></thead>
          <tbody>
            <tr><td>1</td><td>600519</td><td>贵州茅台</td><td>3,200</td><td>58,240,000.00</td><td class="highlight-warning" data-issue-ids="ISS-002">16.60</td></tr>
            <tr><td>2</td><td>000858</td><td>五粮液</td><td>180,000</td><td>39,600,000.00</td><td>11.28%</td></tr>
            <tr><td>3</td><td>300750</td><td>宁德时代</td><td>12,000</td><td>28,800,000.00</td><td>8.21%</td></tr>
            <tr><td>4</td><td>601318</td><td>中国平安</td><td>300,000</td><td>24,900,000.00</td><td>7.10%</td></tr>
            <tr><td>5</td><td>000001</td><td>平安银行</td><td>1,200,000</td><td>18,000,000.00</td><td>5.13%</td></tr>
          </tbody>
        </table>
      </div>

      <div data-node-id="sec5.4">
        <h4>5.4 报告期末基金债券投资组合</h4>
        <table class="doc-table">
          <thead><tr><th>序号</th><th>债券品种</th><th>公允价值（元）</th><th>占基金资产净值比例(%)</th></tr></thead>
          <tbody>
            <tr><td>1</td><td>国家债券</td><td>10,500,000.00</td><td>3.00%</td></tr>
            <tr><td>2</td><td>金融债券</td><td>8,000,000.00</td><td>2.28%</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="doc-section" data-node-id="sec6">
      <h4>六、开放式基金份额变动</h4>
      <table class="doc-table">
        <thead><tr><th>项目</th><th>份额（份）</th></tr></thead>
        <tbody>
          <tr><td>报告期期初基金份额总额</td><td>305,123,456.78</td></tr>
          <tr><td>报告期期间基金总申购份额</td><td>25,890,123.45</td></tr>
          <tr><td>报告期期间基金总赎回份额</td><td>12,756,791.11</td></tr>
          <tr><td>报告期期末基金份额总额</td><td>318,256,789.12</td></tr>
        </tbody>
      </table>
    </div>

    <div class="doc-section" data-node-id="sec7">
      <h4>七、基金份额持有人信息</h4>
      <table class="doc-table">
        <thead><tr><th>持有人结构</th><th>持有份额（份）</th><th>占总份额比例</th></tr></thead>
        <tbody>
          <tr><td>机构投资者</td><td>190,954,073.47</td><td>60.00%</td></tr>
          <tr><td>个人投资者</td><td>127,302,715.65</td><td>40.00%</td></tr>
          <tr><td>合计</td><td>318,256,789.12</td><td>100.00%</td></tr>
        </tbody>
      </table>
    </div>
  `
  auditStore.issues = [
    {
      id: 'ISS-001', reportId: reportId.value, severity: 'danger', section: 'sec3.2',
      sectionTitle: '3.2 基金净值表现', title: '期末净值偏差超过 20%',
      description: '本期期末基金份额净值 1.234 元，上期 0.987 元，偏差 25.03%',
      ruleId: 'R-0412', highlightPos: { type: 'paragraph', nodeId: 'sec3.2' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:32',
      diffValue: '+25.03%', aiSuggestion: '建议核实上期净值数据，若确认变更则补充说明原因。',
    },
    {
      id: 'ISS-002', reportId: reportId.value, severity: 'warning', section: 'sec5.3',
      sectionTitle: '5.3 持仓明细', title: '前十大重仓股占比合计超 60%',
      description: '前十大重仓股公允价值占基金资产净值比例合计 62.35%',
      ruleId: 'R-0503', highlightPos: { type: 'table-cell', nodeId: 'sec5.3' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:33',
      diffValue: '62.35% > 60%', aiSuggestion: '重仓股集中度偏高，建议关注分散化风险，确认是否合规。',
    },
    {
      id: 'ISS-003', reportId: reportId.value, severity: 'info', section: 'sec1',
      sectionTitle: '1 重要提示', title: '基金经理变更未在重大事项中体现',
      description: '据公开信息，基金经理于 2026-02-15 变更，但报告未提及',
      ruleId: 'R-0201', highlightPos: { type: 'paragraph', nodeId: 'sec1' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:34',
      diffValue: '', aiSuggestion: '建议在重大事项中补充基金经理变更的说明。',
    },
    {
      id: 'ISS-004', reportId: reportId.value, severity: 'warning', section: 'sec5.1',
      sectionTitle: '5.1 资产组合', title: '资产组合合计占比误差',
      description: '各类资产占比合计 99.98%，与100%存在0.02%误差',
      ruleId: 'R-0102', highlightPos: { type: 'table-cell', nodeId: 'sec5.1' },
      status: '已忽略', handler: '张三', handledAt: '2026-04-28 11:00', createdAt: '2026-04-28 10:35',
      diffValue: '99.98% ≠ 100%', aiSuggestion: '',
    },
  ]
  auditStore.issuesTotal = 4
}

"""
端到端流程验证脚本
覆盖：文件读取 -> 文件分拣 -> 信息提取 -> 审文审核 -> 结果复核
"""
import os
import sys
import asyncio
import traceback

os.chdir('/Users/amonmiao/Desktop/数字员工/backend')
sys.path.insert(0, '.')

# 必须先加载配置
from app.core.config import settings

from app.services.docx_parser import parse_docx
from app.services.docx_preprocessor import preprocess_docx
from app.core.database import SessionLocal
from app.models.models import Fund, Report

# 测试文件
docx_path = '/Users/amonmiao/Desktop/数字员工/docs/040003_q1_华安现金富利投资基金2025年第1季度报告.docx'

issues_found = []

def log_issue(step, severity, detail, exception=None):
    issues_found.append({"step": step, "severity": severity, "detail": detail, "exception": str(exception) if exception else None})
    icon = "🔴" if severity == "阻断" else "🟠" if severity == "严重" else "🟡"
    print(f"  {icon} [{severity}] {detail}")
    if exception:
        print(f"     异常: {type(exception).__name__}: {exception}")


print("=" * 60)
print(" 端到端流程验证 — 040003_q1 季度报告")
print("=" * 60)

# ============================================================
# Step 1: 文件读取
# ============================================================
print("\n📁 【Step 1】文件读取")
print(f"   文件: {os.path.basename(docx_path)}")
print(f"   大小: {os.path.getsize(docx_path)} bytes")
if not os.path.exists(docx_path):
    log_issue("文件读取", "阻断", "文件不存在")
else:
    print("   ✅ 文件读取成功")

# ============================================================
# Step 2: 文件分拣 / DOCX 解析
# ============================================================
print("\n📄 【Step 2】DOCX 解析 (docx_parser.parse_docx)")
try:
    parsed = parse_docx(docx_path)
    print(f"   raw_text: {len(parsed['raw_text'])} chars")
    print(f"   paragraphs: {len(parsed['paragraphs'])}")
    print(f"   tables: {len(parsed['tables'])}")
    print(f"   sections: {len(parsed['sections'])}")
    print(f"   body_order: {len(parsed['body_order'])}")
    print("   ✅ DOCX 解析成功")
except Exception as e:
    log_issue("DOCX解析", "阻断", "parse_docx 抛出异常", e)
    traceback.print_exc()
    parsed = None

# ============================================================
# Step 3: 预处理 / 文档结构化
# ============================================================
print("\n🔧 【Step 3】预处理 / 文档结构化 (docx_preprocessor.preprocess_docx)")
preprocessed = None
try:
    preprocessed = preprocess_docx(docx_path, report_id='test-040003-q1')
    print(f"   返回类型: {type(preprocessed).__name__}")
    if hasattr(preprocessed, 'document_tree'):
        print(f"   document_tree: {len(preprocessed.document_tree)} nodes")
    if hasattr(preprocessed, 'content_html'):
        print(f"   content_html: {len(preprocessed.content_html)} chars")
    if hasattr(preprocessed, 'total_chars'):
        print(f"   total_chars: {preprocessed.total_chars}")
    if hasattr(preprocessed, 'sections'):
        print(f"   sections: {len(preprocessed.sections)}")
    print("   ✅ 预处理成功")
except Exception as e:
    log_issue("预处理", "阻断", "preprocess_docx 抛出异常", e)
    traceback.print_exc()

# ============================================================
# Step 4: 信息提取 (LLM 结构化提取)
# ============================================================
print("\n🤖 【Step 4】LLM 结构化信息提取 (extraction.extract_structured_data)")
print(f"   LLM_API_KEY 配置状态: {'✅ 已配置' if settings.LLM_API_KEY else '❌ 为空'}")
print(f"   LLM_API_BASE: {settings.LLM_API_BASE}")
print(f"   LLM_MODEL: {settings.LLM_MODEL}")

extraction_result = None
if not settings.LLM_API_KEY:
    log_issue("信息提取", "阻断", "LLM_API_KEY 为空，无法执行 LLM 结构化提取")
    print("   ⚠️ 跳过 LLM 提取（配置问题）")
elif preprocessed is None:
    log_issue("信息提取", "阻断", "前置步骤（预处理）失败，无法执行提取")
else:
    try:
        from app.services.extraction import extract_structured_data
        sections = [s.to_dict() if hasattr(s, 'to_dict') else dict(s) for s in preprocessed.sections]
        raw_text = preprocessed.raw_text if hasattr(preprocessed, 'raw_text') else parsed.get('raw_text', '')

        extraction_result = asyncio.run(extract_structured_data(
            sections=sections,
            raw_text=raw_text,
            report_type="q1"
        ))
        print(f"   成功任务数: {extraction_result.success_count}/5")
        print(f"   总 token: {extraction_result.total_tokens}")
        for r in extraction_result.all_results:
            status = "✅" if r.success else "❌"
            print(f"   {status} {r.task}: {r.error or 'OK'}")
        print("   ✅ LLM 提取完成")
    except Exception as e:
        log_issue("信息提取", "阻断", "extract_structured_data 抛出异常", e)
        traceback.print_exc()

# ============================================================
# Step 5: 规则引擎审核
# ============================================================
print("\n⚖️  【Step 5】规则引擎审核 (rules_engine.run_rules)")
try:
    from app.services.rules_engine import run_rules, RuleContext

    extracted_data = {}
    if extraction_result:
        extracted_data = extraction_result.to_parsed_structure_data()

    # RuleContext 现在需要 sections（list[dict]）
    sections_dict = []
    if preprocessed and hasattr(preprocessed, 'sections'):
        sections_dict = [s.to_dict() if hasattr(s, 'to_dict') else dict(s) for s in preprocessed.sections]

    ctx = RuleContext(
        report_id='test-040003-q1',
        report_type='季报',
        sections=sections_dict,
        extracted_data=extracted_data if extracted_data else None,
    )
    issues = run_rules(ctx)
    print(f"   检出 Issue 数: {len(issues)}")
    for i, issue in enumerate(issues[:5]):
        print(f"   - [{issue.severity}] {issue.title}")
    if len(issues) > 5:
        print(f"   ... 共 {len(issues)} 条")
    print("   ✅ 规则引擎执行成功")
except Exception as e:
    log_issue("规则引擎", "严重", "run_rules 抛出异常", e)
    traceback.print_exc()

# ============================================================
# Step 6: 数据库验证
# ============================================================
print("\n🗄️  【Step 6】数据库验证 (db_validator.run_db_validation)")
try:
    from app.services.db_validator import run_db_validation
    extracted_data = extraction_result.to_parsed_structure_data() if extraction_result else {}
    db_result = run_db_validation(report_id='test-040003-q1', extracted_data=extracted_data)
    print(f"   返回类型: {type(db_result).__name__}")
    print(f"   内容: {db_result}")
    print("   ✅ DB 验证执行成功")
except Exception as e:
    log_issue("DB验证", "严重", "run_db_validation 抛出异常", e)
    traceback.print_exc()

# ============================================================
# Step 7: AI 文字审核
# ============================================================
print("\n✍️  【Step 7】AI 文字审核 (text_auditor.run_text_audit)")
if not settings.LLM_API_KEY:
    log_issue("文字审核", "阻断", "LLM_API_KEY 为空，无法执行 AI 文字审核")
    print("   ⚠️ 跳过 AI 文字审核（配置问题）")
elif preprocessed is None:
    log_issue("文字审核", "阻断", "前置步骤（预处理）失败，无法执行文字审核")
else:
    try:
        from app.services.text_auditor import run_text_audit
        sections = [s.to_dict() if hasattr(s, 'to_dict') else dict(s) for s in preprocessed.sections]
        extracted_data = extraction_result.to_parsed_structure_data() if extraction_result else None

        audit_results = asyncio.run(run_text_audit(
            sections=sections,
            extracted_data=extracted_data,
        ))
        print(f"   返回维度数: {len(audit_results)}")
        for r in audit_results:
            print(f"   - {r.get('dimension')}: {r.get('status')}")
        print("   ✅ AI 文字审核完成")
    except Exception as e:
        log_issue("文字审核", "严重", "run_text_audit 抛出异常", e)
        traceback.print_exc()

# ============================================================
# Step 8: API 层端到端测试（上传 + 触发审核）
# ============================================================
print("\n🌐 【Step 8】API 层端到端测试（上传 + 审核 Pipeline）")
print("   测试 /api/reports/upload 与 /api/reports/{id}/audit")

import requests

# 登录获取 token
try:
    login_res = requests.post('http://localhost:8000/api/auth/login', json={
        'username': 'admin',
        'password': 'admin123'
    })
    if login_res.status_code != 200:
        log_issue("API登录", "阻断", f"登录失败: HTTP {login_res.status_code}, {login_res.text}")
        token = None
    else:
        token = login_res.json().get('access_token')
        print("   ✅ 登录成功，获取 token")
except Exception as e:
    log_issue("API登录", "阻断", "登录请求异常", e)
    token = None

uploaded_report_id = None
if token:
    # 上传文件
    try:
        with open(docx_path, 'rb') as f:
            files = {'file': (os.path.basename(docx_path), f, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')}
            data = {
                'fund_code': '040003',
                'report_type': 'q1',
                'period_end': '2025-03-31',
            }
            headers = {'Authorization': f'Bearer {token}'}
            upload_res = requests.post('http://localhost:8000/api/reports/upload', files=files, data=data, headers=headers)
            print(f"   上传响应: HTTP {upload_res.status_code}")
            if upload_res.status_code in (200, 201):
                uploaded_report_id = upload_res.json().get('id')
                print(f"   ✅ 上传成功，报告 ID: {uploaded_report_id}")
            else:
                log_issue("API上传", "严重", f"上传失败: HTTP {upload_res.status_code}, {upload_res.text[:200]}")
    except Exception as e:
        log_issue("API上传", "严重", "上传请求异常", e)

if uploaded_report_id:
    # 触发审核
    try:
        headers = {'Authorization': f'Bearer {token}'}
        audit_res = requests.post(f'http://localhost:8000/api/reports/{uploaded_report_id}/audit', headers=headers, json={})
        print(f"   审核触发响应: HTTP {audit_res.status_code}")
        print(f"   响应体: {audit_res.text[:300]}")
        if audit_res.status_code in (200, 202):
            print("   ✅ 审核任务已触发")
        else:
            log_issue("API审核触发", "严重", f"审核触发失败: HTTP {audit_res.status_code}, {audit_res.text[:200]}")
    except Exception as e:
        log_issue("API审核触发", "严重", "审核请求异常", e)

    # 获取报告内容
    try:
        headers = {'Authorization': f'Bearer {token}'}
        content_res = requests.get(f'http://localhost:8000/api/reports/{uploaded_report_id}/content', headers=headers)
        print(f"   内容获取响应: HTTP {content_res.status_code}")
        if content_res.status_code == 200:
            data = content_res.json()
            print(f"   content_html: {len(data.get('content_html', ''))} chars")
            print(f"   total_sections: {data.get('total_sections')}")
            print("   ✅ 报告内容获取成功")
        else:
            log_issue("API内容获取", "严重", f"内容获取失败: HTTP {content_res.status_code}, {content_res.text[:200]}")
    except Exception as e:
        log_issue("API内容获取", "严重", "内容请求异常", e)

    # 获取问题列表
    try:
        headers = {'Authorization': f'Bearer {token}'}
        issues_res = requests.get(f'http://localhost:8000/api/reports/{uploaded_report_id}/issues?page=1&page_size=10', headers=headers)
        print(f"   问题列表响应: HTTP {issues_res.status_code}")
        if issues_res.status_code == 200:
            data = issues_res.json()
            print(f"   total: {data.get('total')}")
            print(f"   items: {len(data.get('items', []))}")
            print("   ✅ 问题列表获取成功")
        else:
            log_issue("API问题列表", "严重", f"问题列表获取失败: HTTP {issues_res.status_code}, {issues_res.text[:200]}")
    except Exception as e:
        log_issue("API问题列表", "严重", "问题列表请求异常", e)

# ============================================================
# 汇总
# ============================================================
print("\n" + "=" * 60)
print(" 问题汇总")
print("=" * 60)

blocking = [i for i in issues_found if i['severity'] == '阻断']
serious = [i for i in issues_found if i['severity'] == '严重']
warning = [i for i in issues_found if i['severity'] == '警告']

print(f"\n🔴 阻断性问题: {len(blocking)}")
for i in blocking:
    print(f"   [{i['step']}] {i['detail']}")

print(f"\n🟠 严重问题: {len(serious)}")
for i in serious:
    print(f"   [{i['step']}] {i['detail']}")

print(f"\n🟡 警告/建议: {len(warning)}")
for i in warning:
    print(f"   [{i['step']}] {i['detail']}")

if not issues_found:
    print("\n✅ 未发现明显问题，流程通顺！")
else:
    print(f"\n总计: {len(issues_found)} 个问题")

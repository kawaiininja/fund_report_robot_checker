import asyncio
from backend.app.services.scanner import DocumentClassifier, _FILENAME_PATTERN

def test():
    # Test SubTask 3.1 & 3.2
    filename = "040008_annual_华安策略优选混合型证券投资基金2025年年度报告.docx"
    cls = DocumentClassifier.classify_by_filename(filename)
    print("Classified:", cls)
    assert cls["fund_code"] == "040008"
    assert cls["report_type"] == "annual"

if __name__ == "__main__":
    test()

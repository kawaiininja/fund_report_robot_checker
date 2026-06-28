from fund_extraction.models import DocumentExtractionResult, ShareChangeRow
from fund_extraction.stats import compute_stats


def test_compute_stats_share_full_rate():
    docs = [
        DocumentExtractionResult(
            file_path="/a.docx",
            share_changes=[
                ShareChangeRow(
                    begin_share="1",
                    end_share="2",
                    subscription_share="3",
                    redemption_share="4",
                )
            ],
        )
    ]
    stats = compute_stats(docs, [])
    assert stats["share_change_full_fields"] == 1
    assert stats["share_change_full_rate"] == 1.0

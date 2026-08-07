"""DbConfigLoader 基金注册表 establish_date 管线测试。

回归背景：fund.established_date 在 DB 中有值（如 021937 → 2025-03-11），
但 _load_fund_registry 恒写 establish_date=None，导致勾稽引擎的
首期/成立前期间豁免永不生效（首期无上年度列误报 45 条）。
"""

from datetime import date

from app.models.models import Fund, FundCategoryInfo
from app.services.ufa.db_config_loader import DbConfigLoader


def _seed_fund(db, *, code: str, established: date | None):
    db.add(Fund(code=code, name=f"基金{code}", established_date=established))
    db.add(FundCategoryInfo(fund_code=code, fund_name=f"基金{code}", fund_type="股票型"))
    db.commit()


def test_fund_registry_carries_established_date(db):
    _seed_fund(db, code="021937", established=date(2025, 3, 11))

    loader = DbConfigLoader(db)
    registry = loader._load_fund_registry()

    fund = registry.get_fund("021937")
    assert fund is not None
    assert fund.establish_date == "2025-03-11"


def test_fund_registry_establish_date_none_when_unknown(db):
    _seed_fund(db, code="999999", established=None)

    loader = DbConfigLoader(db)
    registry = loader._load_fund_registry()

    fund = registry.get_fund("999999")
    assert fund is not None
    assert fund.establish_date is None

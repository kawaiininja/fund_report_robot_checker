import pytest
from sqlalchemy.orm import Session
from app.models.models import PageModuleRegistry
from scripts.seed_page_modules import seed_modules, MODULES_DATA

def test_seed_page_modules(db: Session):
    # Run the seed function using the test db_session
    seed_modules(db=db)
    
    # Query the database
    modules = db.query(PageModuleRegistry).filter_by(page_key="rules_engine").all()
    
    # Assert all 4 modules were created
    assert len(modules) >= len(MODULES_DATA)
    
    module_keys = [m.module_key for m in modules]
    for data in MODULES_DATA:
        assert data["module_key"] in module_keys
        
        # Check specific module to ensure data is correct
        if data["module_key"] == "classification":
            classification_module = next((m for m in modules if m.module_key == "classification"), None)
            assert classification_module is not None
            assert classification_module.display_name == "报告分类"
            assert classification_module.icon == "🏷️"
            assert classification_module.config_schema is not None


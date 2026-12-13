from sqlalchemy import inspect
from app.models.models import IntegrationApiKey


def test_integration_api_key_columns_match_contract():
    columns = {column.name: column for column in inspect(IntegrationApiKey).columns}
    assert set(columns) == {
        "id", "user_id", "name", "key_prefix", "key_hash", "scopes",
        "expires_at", "revoked_at", "last_used_at", "last_used_ip",
        "created_by", "created_at",
    }
    assert columns["user_id"].nullable is False
    assert columns["key_hash"].unique is True
    assert columns["key_prefix"].type.length == 16
    assert columns["last_used_ip"].type.length == 64

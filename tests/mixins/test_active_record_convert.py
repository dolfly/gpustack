"""``convert_without_saving`` must accept both dict and SQLModel sources.

The pre-fix implementation called ``cls.parse_obj(source, update=update)`` for
dict sources and ``cls.from_orm(source, update=update)`` for SQLModel sources.
SQLModel 0.0.68 removed both ``parse_obj`` and ``from_orm`` (their ``update``
override was the only thing making the ``update=`` keyword legal), so on a
freshly-built image the call fell through to pydantic v2's deprecated
``BaseModel.parse_obj``, which does not accept ``update`` — ``TypeError`` on
every dict-sourced ``create``, most visibly ``POST /v2/models`` returning 500.

The fix routes both branches through ``model_validate``, which keeps the
``update`` override in every SQLModel release (<=0.0.67 and >=0.0.68 alike).

``GPUInstanceType`` stands in for every model with the shape, as in the other
``tests/mixins/test_active_record_*`` cases: the fix is in the shared
``ActiveRecordMixin``, so ``Model`` (and every other table model) inherits it.
"""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from gpustack.schemas.gpu_instance_types import GPUInstanceType, GPUInstanceTypeSpec


def _source_dict(**overrides):
    data = {
        "cluster_id": 1,
        "name": "A100-80GB",
        "spec": {"display_name": None},
        "snapshot": "sha1:abc123",
    }
    data.update(overrides)
    return data


def _sqlmodel_row(**overrides):
    fields = {
        "name": "L40S",
        "spec": GPUInstanceTypeSpec(display_name=None),
        "snapshot": "sha1:def456",
    }
    fields.update(overrides)
    return GPUInstanceType(**fields)


def test_dict_source_is_parsed_without_update():
    obj = GPUInstanceType.convert_without_saving(_source_dict())
    assert isinstance(obj, GPUInstanceType)
    assert obj.name == "A100-80GB"
    assert obj.snapshot == "sha1:abc123"


def test_dict_source_applies_update_override():
    obj = GPUInstanceType.convert_without_saving(
        _source_dict(), update={"name": "H100"}
    )
    assert obj.name == "H100"
    assert obj.snapshot == "sha1:abc123"


def test_sqlmodel_source_is_parsed_without_update():
    obj = GPUInstanceType.convert_without_saving(_sqlmodel_row())
    assert isinstance(obj, GPUInstanceType)
    assert obj.name == "L40S"
    assert obj.snapshot == "sha1:def456"


def test_sqlmodel_source_applies_update_override():
    obj = GPUInstanceType.convert_without_saving(
        _sqlmodel_row(), update={"name": "L20"}
    )
    assert obj.name == "L20"


def test_same_class_source_mutates_in_place():
    src = _sqlmodel_row()
    obj = GPUInstanceType.convert_without_saving(src, update={"name": "L20"})
    assert obj is src
    assert obj.name == "L20"


@pytest.mark.asyncio
async def test_create_persists_a_dict_source():
    # The persistence half of POST /v2/models: ``create`` -> ``save`` must
    # round-trip a dict source through ``convert_without_saving``.
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(GPUInstanceType.__table__.create)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            created = await GPUInstanceType.create(session, _source_dict())
            assert created is not None
            assert created.id is not None
            assert created.name == "A100-80GB"

            fetched = await session.get(GPUInstanceType, created.id)
            assert fetched is not None
            assert fetched.name == "A100-80GB"
            assert fetched.snapshot == "sha1:abc123"
    finally:
        await engine.dispose()

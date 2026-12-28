"""Workspace routes of the customers. Every member lists and reads; owners and admins add, change and delete."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from services import customers
from services.auth import Principal, current_principal, require_role
from services.refusals import Refused
from services.supabase_client import get_supabase


router = APIRouter(prefix='/customers', tags=['customers'])
admin_only = require_role('admin')


class Customer(BaseModel):
    model_config = ConfigDict(extra='forbid')

    name: str = Field(max_length=2000)
    kind: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=2000)
    email: str | None = Field(default=None, max_length=2000)
    address: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=40000)
    force: StrictBool = False


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')

    name: str | None = Field(default=None, max_length=2000)
    kind: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=2000)
    email: str | None = Field(default=None, max_length=2000)
    address: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=40000)
    version: str | None = Field(default=None, max_length=64)


def _guarded(call):
    """The service's answers as the refusals the screen knows (a code, never a sentence)."""
    try:
        return call()
    except customers.Invalid as exc:
        raise Refused(422, 'customer_invalid', {'field': exc.field, 'reason': exc.reason, 'limit': customers.LIMITS[exc.field]}) from None
    except customers.Missing:
        raise Refused(404, 'customer_missing') from None
    except customers.Changed:
        raise Refused(409, 'customer_changed') from None
    except customers.Refused:
        raise Refused(403, 'customer_refused') from None


@router.get('')
def list_customers(kind: str = Query('', max_length=20), recent: bool = False,
                   q: str = Query('', max_length=200), offset: int = Query(0, ge=0, le=100000), who: Principal = Depends(current_principal)):
    page = _guarded(lambda: customers.list_page(get_supabase(), who.workspace_id, q, offset, kind, recent))
    return {**page, 'can_change': who.has_role('admin'), 'kinds': customers.KINDS}


@router.post('', dependencies=[Depends(admin_only)])
def add_customer(body: Customer, who: Principal = Depends(current_principal)):
    fields = body.model_dump(exclude={'force'}, exclude_none=True)
    return _guarded(lambda: customers.add(get_supabase(), who.workspace_id, fields, force=body.force))


@router.get('/{customer_id}')
def get_customer(customer_id: UUID, who: Principal = Depends(current_principal)):
    row = _guarded(lambda: customers.get(get_supabase(), who.workspace_id, str(customer_id)))
    return {'customer': row, 'can_change': who.has_role('admin'), 'kinds': customers.KINDS}


@router.put('/{customer_id}', dependencies=[Depends(admin_only)])
def change_customer(customer_id: UUID, body: Change, who: Principal = Depends(current_principal)):
    fields = body.model_dump(exclude={'version'}, exclude_none=True)
    row = _guarded(lambda: customers.change(get_supabase(), who.workspace_id, str(customer_id), fields, body.version))
    return {'customer': row}


@router.delete('/{customer_id}', dependencies=[Depends(admin_only)])
def delete_customer(customer_id: UUID, who: Principal = Depends(current_principal)):
    _guarded(lambda: customers.remove(get_supabase(), who.workspace_id, str(customer_id)))
    return {'deleted': True}

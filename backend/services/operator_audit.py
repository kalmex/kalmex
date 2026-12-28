"""Record operator actions before running them, without request bodies or credentials."""
import os
from security_rules import operator_id as operator_id
from services.supabase_client import get_supabase


def record(method, route):
    actor = operator_id(os.environ)
    result = get_supabase().rpc('kalmex_operator_audit', {
        'p_actor': actor, 'p_action': method + ' ' + route}).execute().data
    if result is not True:
        raise RuntimeError('Operator audit was not recorded')

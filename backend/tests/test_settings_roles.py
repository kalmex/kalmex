"""Feature 1.3 (W4): every part of user_settings is classified as a member's working state or a setting.

The database lets a member change only the working-state keys (kalmex_private.member_state_keys); the
backend mirrors the list (the settings rights contract). This checks that the two lists agree, and that
every automation-config key the backend reads or writes is classified, so a new key cannot slip in
unnoticed (it would be a setting, refused for members, which is the safe side; this makes the choice
explicit).
"""
import re
from pathlib import Path

MEMBER_STATE_KEYS: dict[str, str] = {
    'agent_ask': 'open question windows of a conversation',
    'brief_marks': 'what the last morning brief counted',
    'brief_reference': 'the reference point of the morning brief',
    'brief_state': 'when the brief was last read',
    'conversation_goal': 'the goal of the running conversation',
    'crm_groups': 'lead groups of the client desk',
    'enrollments': 'enrolment requests of a conversation',
    'event_scan_offset': 'how far the event scan has read',
    'insights_snapshot': 'the last social insights snapshot',
    'last_lead_import': 'the report of the last lead import',
    'milestones': 'records already announced',
    'product_costs': 'unit costs of products (business data)',
    'saved_chats': 'names of saved chats',
    'subscribers': 'e-mail lists and flows (business data)',
    'task_intake': 'open date questions of new tasks',
    'voiceprint': 'speaker identity samples',
}

# Keys of autonomy_levels._cfg that are settings: owners and admins only (listed so the classification
# test knows every key the backend uses; anything not in MEMBER_STATE_KEYS is a setting anyway).
SETTING_KEYS: dict[str, str] = {
    'agent_charters': 'automation rules of each agent, with their per-rule and monthly allowances',
    'event_allowances': 'spending allowances of event-driven work',
    'knowledge_folder': 'where the knowledge is read from',
    'learning_stories': 'the learning-story schedule',
    'brief_sections': 'what the morning brief contains',
    'loop_smith': 'what the loop smith reports on',
    'analyst': 'the weekly analyst (its state is written by the job worker)',
    'sentinel': 'the condition watchers (their state is written by the job worker)',
    'auto_story': 'the daily story (its drafts are written by the job worker)',
}

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
DYNAMIC = {'?key', '?o["key"]', '?routine_key', '?_cfg_key(name', '?CONFIG_KEY'}   # standing orders, stores


def _migration_keys() -> set[str]:
    from db.tools import final_schema
    return set(re.findall(r"\(\s*'([^']+)'\s*,", final_schema.rows('kalmex_private.member_state_keys')))


def _backend_keys(root: Path = BACKEND) -> dict[str, set[str]]:
    consts, keys = {}, {}
    files = [p for p in root.rglob('*.py') if 'tests' not in p.relative_to(root).parts]
    for p in files:
        for m in re.finditer(r"^(\w+)\s*=\s*['\"]([\w:.\-]+)['\"]", p.read_text(encoding='utf-8', errors='replace'), re.M):
            consts[(p, m.group(1))] = m.group(2)
    pats = [r"(?:get|set)_automation_config\(\s*[\w\[\]'\".]+\s*,\s*([^,\)]+)",
            r"_cfg['\"]\s*(?:,\s*\{\}\s*)?\)\s*(?:or\s*\{\}\s*\)?)?\s*\.(?:get|setdefault|pop)\(\s*([^,\)]+)",
            r"_cfg['\"]\]\s*\[\s*([^\]]+)\]"]
    for p in files:
        text = p.read_text(encoding='utf-8', errors='replace')

        def resolve(tok):
            tok = tok.strip()
            if tok[:1] in "'\"":
                return tok.strip("'\"")
            return consts.get((p, tok), '?' + tok)
        for pat in pats:
            for m in re.finditer(pat, text):
                keys.setdefault(resolve(m.group(1)), set()).add(p.relative_to(root).as_posix())
        for m in re.finditer(r"_cfg['\"]\s*,\s*\{\}\s*\)\s*\.update\((\w+)=", text):
            keys.setdefault(m.group(1), set()).add(p.relative_to(root).as_posix())
    return keys


def test_the_member_list_is_the_same_in_the_database_and_the_backend():
    assert _migration_keys() == set(MEMBER_STATE_KEYS)


def test_every_automation_config_key_is_classified():
    def unclassified(found):
        return {k: sorted(v) for k, v in found.items()
                if k not in MEMBER_STATE_KEYS and k not in SETTING_KEYS and k not in DYNAMIC}
    found = _backend_keys()
    assert not unclassified(found), f'classify these keys in the settings rights contract: {unclassified(found)}'


def test_the_key_scan_finds_a_planted_unclassified_key(tmp_path):
    """The scan is not vacuous: a key a module reads is found, and one nobody classified is reported. (S111: the
    imported product's automation settings were its only readers; with them gone the backend reads none.)"""
    (tmp_path / 'planted.py').write_text("value = get_automation_config(user_id, 'planted_new_key')\n", encoding='utf-8')
    found = _backend_keys(tmp_path)
    assert found == {'planted_new_key': {'planted.py'}}, found
    assert 'planted_new_key' not in MEMBER_STATE_KEYS and 'planted_new_key' not in SETTING_KEYS

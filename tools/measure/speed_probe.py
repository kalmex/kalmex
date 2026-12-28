"""Import measured costs from archived reports. The live chat probe was retired."""
from pathlib import Path

from services.ai import catalog

ROOT = Path(__file__).resolve().parents[2]
KIND = 'conversation'
BARS = catalog.bars(KIND)


def measures(candidate: dict, report: dict, evidence: str) -> dict:
    """The figures of one candidate as the catalogue keeps them (catalogue/measured.json, design 3.1): the first token,
    the first visible word on answers, the decision (right of total), committed, notes shown, lookups, USD and the
    token mix per reply, with its date, effort, phases and the evidence file. The 22 Nov run's figures for Claude
    Sonnet 5.5 are this function of its report."""
    s = candidate['summary']
    answers = (candidate.get('first_word_ms') or {}).get('answers') or {}
    decision = candidate.get('decision') or {}
    return {'measured_on': report['date'], 'effort': candidate.get('effort'), 'evidence': evidence,
            'probe_version': report.get('probe_version'), 'prompt_sha256': (report.get('prompt') or {}).get('sha256'),
            'phases': list(report.get('phases') or []), 'partial': bool(candidate.get('partial')),
            'first_token_ms': {k: (candidate.get('first_token_ms') or {}).get(k) for k in ('median', 'p90')},
            'first_word_ms': {k: answers.get(k) for k in ('median', 'p90', 'n')},
            'decision': {'right': decision['right'], 'total': decision['total']} if decision.get('total') else None,
            'committed': {'committed': s.get('committed'), 'turns': s.get('turns'), 'share': s.get('committed_share')},
            'notes_shown_share': s.get('leak_rate') if s.get('act_calls') else None,
            'lookups_share': (candidate.get('lookups') or {}).get('share'),
            'usd_per_reply': s.get('usd_per_turn'), 'token_mix': s.get('token_mix_per_turn')}


def record(report: dict, path: Path, *, root: Path | None = None) -> list[str]:
    """After a paid run: each candidate's figures written to the catalogue (catalog.record_measure, the one writer of
    measured.json), the written report as their evidence. A fake run writes nothing; a candidate the budget stopped
    (partial) is not written: its report keeps what it measured. Returns the models written."""
    if report.get('fake'):
        return []
    path = Path(path)
    evidence = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name
    done = []
    for c in report['candidates']:
        if c.get('partial'):
            continue
        catalog.record_measure(c['model'], KIND, measures(c, report, evidence), root=root)
        done.append(c['model'])
    return done

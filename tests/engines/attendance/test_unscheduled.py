"""The Unscheduled day. It depends only on DayContext.unscheduled, which no
recorded TS case has, so the parity cases (test_parity) keep their OffShift results and inputs hashes."""
from engines.attendance import DEFAULT_POLICY, ComputeDayInput, DayContext, compute_day, local_time_ms
from engines.attendance.models import Punch

D = '2026-09-21'  # Monday


def ctx(**over) -> DayContext:
    base = dict(holiday=False, weekly_off=False, leave='none', wfh=False, ot_eligible=True, ot_preapproved_min=None,
                ot_minutes_this_week=0)
    return DayContext(**{**base, **over})


def run(c, punches=()):
    return compute_day(ComputeDayInput('E1', D, None, tuple(punches), c, DEFAULT_POLICY))


def test_a_working_day_with_nothing_scheduled_is_unscheduled():
    day = run(ctx(unscheduled=True))
    assert day.status == 'Unscheduled'
    assert (day.worked_min, day.scheduled_min, day.ot.minutes, day.flags) == (0, 0, 0, ())
    # Punches are not evaluated without a shift, as for OffShift.
    worked = run(ctx(unscheduled=True), [Punch('p1', local_time_ms(D, '09:00'), 'in', 'fingerprint', 'zkteco')])
    assert worked.status == 'Unscheduled' and worked.punch_ids == ()


def test_off_days_keep_their_status():
    assert run(ctx(unscheduled=True, weekly_off=True)).status == 'WeeklyOff'
    assert run(ctx(unscheduled=True, holiday=True)).status == 'Holiday'
    assert run(ctx(unscheduled=True, holiday=True)).ot.day_type == 'holiday'


def test_without_the_input_the_day_stays_off_shift_with_the_same_hash():
    old = run(ctx())
    assert old.status == 'OffShift'
    # None is left out of the hash input; an explicit value is part of it.
    assert run(ctx(unscheduled=None)).inputs_hash == old.inputs_hash
    assert run(ctx(unscheduled=True)).inputs_hash != old.inputs_hash
    assert 'unscheduled' not in ctx().to_dict() and ctx(unscheduled=True).to_dict()['unscheduled'] is True


def test_a_shift_wins_over_the_input():
    from tests.engines.attendance.test_compute_day import GENERAL
    day = compute_day(ComputeDayInput('E1', D, GENERAL, (), ctx(unscheduled=True), DEFAULT_POLICY))
    assert day.status == 'Absent'

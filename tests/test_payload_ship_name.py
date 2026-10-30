"""알림 문구에는 사용자가 고른 배(ship) 이름이 나와야 한다. 선단(boat) 이름이 대신 나오면 안 된다."""
import pytest

from services.notify import webpush
from services.snapshot import Observation, Transition


def _transition(ship):
    return Transition(kind='SEAT_OPEN', boat_id=1, target_date='2026-11-21', ship_name=ship,
                      previous_status='full', current_status='open',
                      previous_available=0, current_available=1, source_url='https://x.example')


def _obs(ship):
    return Observation(boat_id=1, target_date='2026-11-21', ship_name=ship, status='open', available=1)


def test_specific_ship_name_is_not_followed_by_the_fleet_name():
    p = webpush.build_payload(_transition('테슬란호'), '은아호')
    assert p['title'].startswith('테슬란호')
    assert '은아호' not in p['title'] and '은아호' not in p['body']


def test_reminder_also_hides_the_fleet_name_for_a_specific_ship():
    p = webpush.build_reminder_payload(_obs('테슬란호'), '은아호')
    assert '은아호' not in p['title'] and '은아호' not in p['body']


@pytest.mark.parametrize('ship', ['1호', '2호', '제3호', '12'])
def test_numbered_ship_keeps_the_fleet_name_so_it_is_not_ambiguous(ship):
    p = webpush.build_payload(_transition(ship), '은아호')
    assert '은아호' in p['body']
    assert '은아호' in webpush.build_reminder_payload(_obs(ship), '은아호')['body']

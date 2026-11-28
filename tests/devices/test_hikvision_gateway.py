"""Hikvision face terminals through the device gateway (ISAPI "HTTP listening host"): an approved terminal's face
check-in becomes a punch for the mapped employee; heartbeats and repeats add nothing; a wrong device key is refused.
The payload shape is the one hajiri/gateway/simulate.py sends (field names from community captures; verify on the
purchased unit)."""
import hashlib
import json
from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange
from django.test import override_settings

from hajiri.db.models import Device, DeviceUserMap, PunchEvent

pytestmark = pytest.mark.django_db

KEY = 'hik-test-key-123'


@pytest.fixture(autouse=True)
def gateway_dev(monkeypatch):
    """The gateway in development mode (a throwaway signing key), built fresh for each test."""
    from hajiri.gateway import runtime
    monkeypatch.setenv('GATEWAY_DEV_MODE', 'true')
    runtime.configure(None)
    yield
    runtime.configure(None)


@pytest.fixture
def hik(demo):
    d = Device.objects.create(company_id=demo['company_id'], branch_id=demo['branch_id'], serial_no='HIK-T1',
                              vendor='hikvision', protocol='isapi', status='active', name='Front door face terminal',
                              comm_key_hash=hashlib.sha256(KEY.encode()).hexdigest(), source_cidr='127.0.0.1/32')
    DeviceUserMap.objects.create(device=d, device_user_pin='7', employee_id=demo['sita'], valid=DateRange(date(2026, 1, 1), None))
    return d


def _event(pin='7', when='2026-11-27T09:52:10+05:45', minor=75, mode='face'):
    return {'ipAddress': '10.0.0.5', 'dateTime': when, 'eventType': 'AccessControllerEvent', 'eventState': 'active',
            'AccessControllerEvent': {'deviceName': 'Front door', 'majorEventType': 5, 'subEventType': minor,
                                      'employeeNoString': pin, 'serialNo': 'HIK-T1', 'currentVerifyMode': mode,
                                      'attendanceStatus': 'checkIn'}}


def _post(client, body, key=KEY):
    headers = {'HTTP_X_DEVICE_KEY': key} if key else {}
    return client.post('/hikvision/event?sn=HIK-T1', data=json.dumps(body), content_type='application/json',
                       REMOTE_ADDR='127.0.0.1', **headers)


@override_settings(ROOT_URLCONF='hajiri.gateway.urls')
def test_face_check_in_becomes_a_punch(client, hik, demo):
    r = _post(client, {'ipAddress': '10.0.0.5', 'dateTime': '2026-11-27T09:50:00+05:45', 'eventType': 'heartBeat'})
    assert r.status_code == 200 and r.content.startswith(b'OK')
    assert PunchEvent.objects.filter(device=hik).count() == 0
    r = _post(client, _event())
    assert r.status_code == 200, r.content
    p = PunchEvent.objects.get(device=hik)
    assert str(p.employee_id) == demo['sita'] and p.verify_mode == 'face' and p.direction == 'in'
    _post(client, _event())                                          # the terminal re-sends: no second punch
    assert PunchEvent.objects.filter(device=hik).count() == 1


@override_settings(ROOT_URLCONF='hajiri.gateway.urls')
def test_wrong_key_and_unmapped_pin(client, hik):
    assert _post(client, _event(), key='wrong').status_code == 403
    assert PunchEvent.objects.filter(device=hik).count() == 0
    r = _post(client, _event(pin='999', when='2026-11-27T10:05:00+05:45'))
    assert r.status_code == 200                                       # kept for HR to map, not lost
    assert PunchEvent.objects.filter(device=hik, employee__isnull=False).count() == 0


@override_settings(ROOT_URLCONF='hajiri.gateway.urls')
def test_xml_event_is_understood(client, hik):
    xml = ('<?xml version="1.0" encoding="UTF-8"?><EventNotificationAlert><ipAddress>10.0.0.5</ipAddress>'
           '<dateTime>2026-11-27T18:02:00+05:45</dateTime><eventType>AccessControllerEvent</eventType>'
           '<AccessControllerEvent><majorEventType>5</majorEventType><subEventType>75</subEventType>'
           '<employeeNoString>7</employeeNoString><serialNo>HIK-T1</serialNo><currentVerifyMode>face</currentVerifyMode>'
           '<attendanceStatus>checkOut</attendanceStatus></AccessControllerEvent></EventNotificationAlert>')
    r = client.post('/hikvision/event?sn=HIK-T1', data=xml, content_type='application/xml', REMOTE_ADDR='127.0.0.1',
                    HTTP_X_DEVICE_KEY=KEY)
    assert r.status_code == 200, r.content
    assert PunchEvent.objects.filter(device=hik, direction='out').count() == 1

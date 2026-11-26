from hajiri.web.nav import NavItem, area

NAV: list[NavItem] = [
    NavItem(hub='attendance', label='Field visits', url_name='field:visits', order=70, roles=('manager', *area('attendance')),
            feature='field', icon='map-pin', palette_label='Field visits', keywords=('breaks', 'gps', 'client visits')),
    NavItem(hub='settings', label='Locations', url_name='field:locations', order=50, roles=('hr',), icon='map-pin',
            keywords=('geofence', 'office location', 'breaks', 'field staff')),
    NavItem(hub='my_attendance', label='My roster', url_name='field:my_roster', order=20, employee_only=True, icon='calendar-event',
            keywords=('shift swap', 'my shifts')),
    NavItem(hub='my_attendance', label='Visits & breaks', url_name='field:my_visits', order=30, employee_only=True, feature='field',
            icon='map-pin', keywords=('field visits', 'breaks')),
]

"""A realistic Hulas Group demo for HR to explore: three sister companies with their real kind of work, sites, departments,
shifts, about 160 people with Nepali names, salaries, six weeks of clock-ins turned into attendance by the engine,
leave requests that went through approvals (approved, rejected and still waiting), last month's payroll,
announcements, and a login for everyone.

    HAJIRI_DEMO_PASSWORD=... manage.py seed_hulas_group            # on an EMPTY database (after migrate)

Everything goes through the same services the app uses (adding employees, salaries, leave, approvals, punches and
the attendance engine), so the numbers agree everywhere. People and figures are made up; only the company names are
the group's. Re-running is refused once HINFRA exists.

Tenancy: a setup command that creates the companies it then fills, so it reads across them by design (allowlisted in
tests/core/tenancy_unscoped_reads.json).
"""
from __future__ import annotations

import os
import random
from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from hajiri.company_settings.seed import create_company
from hajiri.core import auth
from hajiri.core.auth import create_user
from hajiri.core.clock import NPT, npt_today
from hajiri.core.companies import create_group_company
from hajiri.db.models import (AppUser, Branch, Company, CompanyGroup, Device, Employee, LeaveType, OrgUnit, PunchEvent,
                              SalaryStructure, SalaryStructureVersion, Shift)

RNG = random.Random(2083)

MALE = ['Aarav', 'Bikash', 'Suman', 'Prakash', 'Ramesh', 'Sanjay', 'Dipesh', 'Rajan', 'Kiran', 'Nabin', 'Sagar', 'Sunil',
        'Anil', 'Bishal', 'Roshan', 'Pawan', 'Hari', 'Gopal', 'Krishna', 'Manoj', 'Santosh', 'Binod', 'Umesh', 'Arjun',
        'Dinesh', 'Rabin', 'Sujan', 'Prabin', 'Kamal', 'Bijay', 'Shyam', 'Narayan', 'Laxman', 'Bhim', 'Ganesh', 'Rupesh']
FEMALE = ['Sita', 'Gita', 'Anita', 'Sunita', 'Rita', 'Nisha', 'Sarita', 'Puja', 'Asmita', 'Sabina', 'Rojina', 'Kabita',
          'Bimala', 'Laxmi', 'Sushila', 'Manisha', 'Pratima', 'Srijana', 'Anjali', 'Rekha', 'Kopila', 'Samjhana', 'Sapana',
          'Mina', 'Durga', 'Radhika', 'Shristi', 'Nirmala']
SURNAMES = ['Sharma', 'Shrestha', 'Adhikari', 'Karki', 'Thapa', 'Magar', 'Gurung', 'Rai', 'Tamang', 'Poudel', 'Bhattarai',
            'Khadka', 'Basnet', 'KC', 'Maharjan', 'Shahi', 'Yadav', 'Chaudhary', 'Mahato', 'Joshi', 'Pandey', 'Ghimire',
            'Dahal', 'Neupane', 'Lama', 'Limbu', 'Bista', 'Rana', 'Acharya', 'Koirala', 'Pokharel', 'Sapkota']
BANKS = [('NIC Asia Bank', 'Teku'), ('Nabil Bank', 'Kamaladi'), ('Global IME Bank', 'Biratnagar'), ('Everest Bank', 'Birgunj'),
         ('NMB Bank', 'Butwal'), ('Himalayan Bank', 'Thamel'), ('Siddhartha Bank', 'Hetauda'), ('Prabhu Bank', 'Pokhara')]
BASIC = {'L1': 21500, 'L2': 27000, 'L3': 35000, 'L4': 46000, 'L5': 62000, 'L6': 88000, 'L7': 135000, 'L8': 190000}

# code, name, email domain, kind of work, branches (code, name, address), shifts used
COMPANIES = [
    ('HINFRA', 'Hulas Infra Pvt. Ltd.', 'hulasinfra.test', [
        ('KTM', 'Kathmandu Head Office', 'Hattisar, Kathmandu'),
        ('HTD', 'Hetauda Bridge Project', 'Hetauda, Makwanpur'),
        ('PKR', 'Pokhara Ring Road Project', 'Lekhnath, Pokhara')]),
    ('HIRON', 'Hulas Iron Industries Pvt. Ltd.', 'hulasiron.test', [
        ('KTM', 'Kathmandu Corporate Office', 'Kamaladi, Kathmandu'),
        ('SMR', 'Simara Steel Plant', 'Jitpur-Simara, Bara')]),
    ('HKHADYA', 'Hulas Khadya Udyog Pvt. Ltd.', 'hulaskhadya.test', [
        ('KTM', 'Kathmandu Office', 'Thapathali, Kathmandu'),
        ('BRT', 'Biratnagar Factory', 'Tankisinuwari, Morang'),
        ('BTW', 'Butwal Depot', 'Butwal, Rupandehi')]),
]

SHIFTS = {
    'OFF': ('Office 10:00-17:00', time(10), time(17), 10, 5, 30),
    'SITE': ('Site 07:00-16:00', time(7), time(16), 15, 5, 60),
    'A': ('Morning 06:00-14:00', time(6), time(14), 10, 5, 30),
    'B': ('Evening 14:00-22:00', time(14), time(22), 10, 5, 30),
    'C': ('Night 22:00-06:00', time(22), time(6), 10, 5, 30),
}

# Departments per company: (unit code, unit name, branch, [(designation, grade, count, shift, ot_eligible)])
DEPTS = {
    'HINFRA': [
        ('MGT', 'Management', 'KTM', [('Managing Director', 'L8', 1, 'OFF', False), ('Executive Assistant', 'L3', 1, 'OFF', False)]),
        ('PRJ', 'Projects', 'KTM', [('Head of Projects', 'L6', 1, 'OFF', False), ('Project Manager', 'L5', 2, 'OFF', False),
                                    ('Planning Engineer', 'L4', 2, 'OFF', False)]),
        ('SITEH', 'Hetauda Site', 'HTD', [('Site Engineer', 'L4', 2, 'SITE', True), ('Site Supervisor', 'L3', 2, 'SITE', True),
                                          ('Equipment Operator', 'L2', 3, 'SITE', True), ('Site Worker', 'L1', 5, 'SITE', True)]),
        ('SITEP', 'Pokhara Site', 'PKR', [('Site Engineer', 'L4', 1, 'SITE', True), ('Site Supervisor', 'L3', 2, 'SITE', True),
                                          ('Surveyor', 'L3', 1, 'SITE', True), ('Site Worker', 'L1', 5, 'SITE', True)]),
        ('PROC', 'Procurement', 'KTM', [('Procurement Manager', 'L5', 1, 'OFF', False), ('Purchase Officer', 'L3', 2, 'OFF', False)]),
        ('FIN', 'Finance & Accounts', 'KTM', [('Finance Manager', 'L6', 1, 'OFF', False), ('Accountant', 'L3', 2, 'OFF', False)]),
        ('HR', 'Human Resources', 'KTM', [('HR Manager', 'L5', 1, 'OFF', False), ('HR Officer', 'L3', 1, 'OFF', False)]),
        ('ADM', 'Administration', 'KTM', [('Admin Officer', 'L3', 1, 'OFF', False), ('Driver', 'L1', 2, 'OFF', True)]),
    ],
    'HIRON': [
        ('MGT', 'Management', 'KTM', [('Managing Director', 'L8', 1, 'OFF', False), ('Plant Head', 'L7', 1, 'OFF', False)]),
        ('MELT', 'Melt Shop', 'SMR', [('Melt Shop Manager', 'L5', 1, 'A', False), ('Furnace Operator', 'L2', 3, 'A', True),
                                      ('Furnace Operator', 'L2', 3, 'B', True), ('Furnace Operator', 'L2', 3, 'C', True),
                                      ('Helper', 'L1', 3, 'A', True)]),
        ('ROLL', 'Rolling Mill', 'SMR', [('Rolling Mill Manager', 'L5', 1, 'A', False), ('Mill Operator', 'L2', 4, 'A', True),
                                         ('Mill Operator', 'L2', 4, 'B', True), ('Helper', 'L1', 3, 'B', True)]),
        ('QC', 'Quality Control', 'SMR', [('QC Manager', 'L5', 1, 'A', False), ('Lab Technician', 'L3', 2, 'A', True)]),
        ('MNT', 'Maintenance', 'SMR', [('Maintenance Engineer', 'L4', 1, 'A', True), ('Electrician', 'L2', 2, 'A', True),
                                       ('Mechanic', 'L2', 2, 'B', True)]),
        ('STR', 'Stores & Logistics', 'SMR', [('Store Keeper', 'L3', 1, 'A', True), ('Forklift Driver', 'L2', 2, 'A', True)]),
        ('SAL', 'Sales & Marketing', 'KTM', [('Sales Manager', 'L5', 1, 'OFF', False), ('Sales Officer', 'L3', 3, 'OFF', False)]),
        ('FIN', 'Finance & Accounts', 'KTM', [('Finance Manager', 'L6', 1, 'OFF', False), ('Accountant', 'L3', 2, 'OFF', False)]),
        ('HR', 'Human Resources', 'KTM', [('HR Manager', 'L5', 1, 'OFF', False), ('HR Officer', 'L3', 1, 'A', False)]),
    ],
    'HKHADYA': [
        ('MGT', 'Management', 'KTM', [('Managing Director', 'L8', 1, 'OFF', False), ('Factory Manager', 'L6', 1, 'A', False)]),
        ('PROD', 'Production', 'BRT', [('Production Supervisor', 'L4', 2, 'A', True), ('Machine Operator', 'L2', 5, 'A', True),
                                       ('Machine Operator', 'L2', 4, 'B', True), ('Production Worker', 'L1', 5, 'A', True)]),
        ('QA', 'Quality & Food Safety', 'BRT', [('Food Safety Officer', 'L4', 1, 'A', False), ('QA Technician', 'L3', 2, 'A', True)]),
        ('PACK', 'Packaging', 'BRT', [('Packaging Supervisor', 'L3', 1, 'A', True), ('Packer', 'L1', 5, 'A', True)]),
        ('DIST', 'Distribution', 'BTW', [('Depot Manager', 'L5', 1, 'OFF', False), ('Delivery Driver', 'L2', 3, 'OFF', True),
                                         ('Loader', 'L1', 2, 'OFF', True)]),
        ('SAL', 'Sales', 'KTM', [('Sales Manager', 'L5', 1, 'OFF', False), ('Area Sales Officer', 'L3', 4, 'OFF', False)]),
        ('FIN', 'Finance & Accounts', 'KTM', [('Finance Manager', 'L6', 1, 'OFF', False), ('Accountant', 'L3', 1, 'OFF', False)]),
        ('HR', 'Human Resources', 'KTM', [('HR Manager', 'L5', 1, 'OFF', False), ('HR Officer', 'L3', 1, 'OFF', False)]),
    ],
}

ATTENDANCE_DAYS = 42
LEAVE_REASONS = ['Family function in my village', 'Fever and cold', "Child's school meeting", 'Medical check-up',
                 'Personal work at the land revenue office', 'Attending a wedding', 'Dashain travel back home']
ANNOUNCEMENTS = [
    ('Tihar holidays', 'The office stays closed for Laxmi Puja and Bhai Tika. Factory shifts follow the roster shared by your supervisor.'),
    ('Safety first on site', 'Helmets, boots and vests are required at every site and plant gate from this week. Ask your supervisor for replacements.'),
    ('Clock in from the app', 'You can now clock in from your phone at the site. Allow location when asked, and use "Fix clock-in" if you forget.'),
]


def _at(day: date, t: time, plus_min: int = 0) -> datetime:
    return datetime.combine(day, t, tzinfo=NPT) + timedelta(minutes=plus_min)


def _safeguards(company_id: str, *, on: bool) -> None:
    """The two four-eyes switches (second HR approval for salary/bank/ID changes; a different payroll approver)."""
    from hajiri.db.models import CompanySetting
    for key, field in (('people.policy', 'makerChecker'), ('payroll.policy', 'separateApprover')):
        row = CompanySetting.objects.for_company(company_id).filter(key=key).first()
        value = {**(row.value if row and isinstance(row.value, dict) else {}), field: on}
        CompanySetting.objects.update_or_create(company_id=company_id, key=key, defaults={'value': value})


class Command(BaseCommand):
    help = 'Seed a realistic Hulas Group demo (three companies, ~160 people, attendance, leave, approvals, payroll).'

    def handle(self, *args, **opts):
        password = os.environ.get('HAJIRI_DEMO_PASSWORD')
        if not password:
            raise CommandError('Set HAJIRI_DEMO_PASSWORD (one password for every demo login).')
        if Company.objects.filter(code='HINFRA').exists():
            raise CommandError('HINFRA already exists: this seed is for an empty database.')
        self.password = password
        self.used_emails: set[str] = set()
        self.logins: list[tuple] = []
        self.today = npt_today()

        with transaction.atomic():
            admin, actors = self._companies()
            for a in actors.values():
                _safeguards(a.company_id, on=False)     # one HR user loads everything; switched back on at the end
            people = {}
            for code, name, domain, branches in COMPANIES:
                self.stdout.write(f'{code}: people, salaries and logins...')
                people[code] = self._people(code, domain, branches, actors[code])
        for code, *_ in COMPANIES:
            with transaction.atomic():
                self.stdout.write(f'{code}: leave and approvals...')
                leave_days = self._leave(code, people[code], actors[code])
            self.stdout.write(f'{code}: six weeks of clock-ins and attendance...')
            self._attendance(code, people[code], leave_days)
            with transaction.atomic():
                self._fixes(code, people[code])
                self._announcements(actors[code])
            self._payroll(code, actors[code])
        for a in actors.values():
            _safeguards(a.company_id, on=True)
        self._summary(people)

    # ------------------------------------------------------------------ companies, group, admin
    def _companies(self):
        first = create_company(COMPANIES[0][0], COMPANIES[0][1])
        create_user(company_id=first['id'], email='admin@hulasgroup.test', name='Group Administrator', password=self.password,
                    roles=['admin', 'hr', 'payroll_admin'])
        admin = AppUser.objects.get(email='admin@hulasgroup.test')
        self.logins.append(('admin@hulasgroup.test', 'Group administrator (all three companies)'))
        actor = auth._user_in(admin, first['id'])
        ids = {COMPANIES[0][0]: first['id']}
        for code, name, *_ in COMPANIES[1:]:
            r = create_group_company(actor, {'code': code, 'name_en': name})
            ids[code] = r['id']
            admin.refresh_from_db()
            actor = auth._user_in(admin, first['id'])
        group_id = Company.objects.filter(pk=first['id']).values_list('group_id', flat=True).first()
        CompanyGroup.objects.filter(pk=group_id).update(name_en='Hulas Group')
        admin.refresh_from_db()
        actors = {code: auth._user_in(admin, cid) for code, cid in ids.items()}
        return admin, actors

    # ------------------------------------------------------------------ people
    def _email(self, first, last, domain):
        base = f"{first}.{last}".lower().replace(' ', '')
        email, n = f'{base}@{domain}', 2
        while email in self.used_emails:
            email, n = f'{base}{n}@{domain}', n + 1
        self.used_emails.add(email)
        return email

    def _people(self, code, domain, branches, actor):
        from hajiri.employees.service import create_employee
        from hajiri.payroll.services import create_assignment
        cid = actor.company_id
        br = {}
        for bcode, bname, address in branches:
            br[bcode] = Branch.objects.create(company_id=cid, code=bcode, name_en=bname, address=address)
        shifts = {}
        for scode, (sname, start, end, gin, gout, brk) in SHIFTS.items():
            shifts[scode] = Shift.objects.create(company_id=cid, code=scode, name_en=sname, start_time=start, end_time=end,
                                                 grace_in_min=gin, grace_out_min=gout, break_minutes=brk)
        structure = SalaryStructure.objects.for_company(cid).get(code='STD')
        version = SalaryStructureVersion.objects.filter(structure=structure).order_by('-version').first()

        people, seq, md = [], 0, None
        unit_rows = {}
        for ucode, uname, bcode, roles in DEPTS[code]:
            unit = OrgUnit.objects.create(company_id=cid, code=ucode, name_en=uname, kind=OrgUnit.Kind.DEPARTMENT, branch=br[bcode])
            head = None
            for designation, grade, count, scode, ot in roles:
                for _ in range(count):
                    seq += 1
                    female = RNG.random() < (0.45 if scode == 'OFF' else 0.22)
                    first = RNG.choice(FEMALE if female else MALE)
                    last = RNG.choice(SURNAMES)
                    years = {'L8': 12, 'L7': 10, 'L6': 8, 'L5': 6, 'L4': 4, 'L3': 3, 'L2': 2, 'L1': 1}[grade]
                    joined = self.today - timedelta(days=RNG.randint(60, 365 * years + 200))
                    if RNG.random() < 0.08:
                        joined = self.today - timedelta(days=RNG.randint(20, 150))      # recent joiners on probation
                    manager = head or md
                    bank, branch_name = RNG.choice(BANKS)
                    body = {
                        'empCode': f'{code[:3]}-{seq:03d}', 'nameEn': f'{first} {last}', 'gender': 'female' if female else 'male',
                        'dob': (date(1972, 1, 1) + timedelta(days=RNG.randint(0, 365 * 30))).isoformat(),
                        'maritalStatus': RNG.choice(['couple', 'single']), 'joinDate': joined.isoformat(),
                        'designation': designation, 'grade': grade, 'phone': f'98{RNG.randint(40000000, 69999999)}',
                        'email': self._email(first, last, domain), 'otEligible': ot, 'weeklyOffDays': [6], 'regime': 'ssf',
                        'ssfId': f'{RNG.randint(10**9, 10**10 - 1)}',
                        'pan': f'{RNG.randint(100000000, 699999999)}', 'bankCode': bank, 'bankBranch': branch_name,
                        'bankAccount': f'{RNG.randint(10, 99)}{RNG.randint(10**12, 10**13 - 1)}',
                        'branchId': str(br[bcode].id), 'orgUnitId': str(unit.id), 'shiftId': str(shifts[scode].id),
                        'employmentType': 'regular', **({'managerId': str(manager.id)} if manager else {}),
                    }
                    if (self.today - joined).days < 180:
                        body['probationEnd'] = (joined + timedelta(days=180)).isoformat()
                    eid = create_employee(actor, body)
                    emp = Employee.objects.get(pk=eid)
                    if head is None and grade >= 'L4':
                        head = emp
                        OrgUnit.objects.filter(pk=unit.pk).update(head_employee=emp)
                    if md is None:
                        md = emp
                        for b in br.values():
                            Branch.objects.filter(pk=b.pk).update(head_employee=emp)
                    p = {'emp': emp, 'unit': ucode, 'grade': grade, 'shift': shifts[scode], 'ot': ot, 'designation': designation}
                    if code == 'HINFRA' and ucode.startswith('SITE') and grade in ('L1', 'L2') and RNG.random() < 0.5:
                        Employee.objects.filter(pk=eid).update(contract_end=self.today + timedelta(days=RNG.randint(10, 120)))
                    people.append(p)
                    basic = BASIC[grade] + RNG.randint(0, 8) * 500
                    create_assignment(actor, {'employeeId': eid, 'structureVersionId': str(version.id),
                                              'from': max(joined, self.today - timedelta(days=400)).isoformat(),
                                              'baseAmounts': {'BASIC': str(basic), 'ALLOWANCE': str(round(basic * 0.15 / 100) * 100)}})
            unit_rows[ucode] = unit
        self._accounts(code, domain, people)
        return people

    def _accounts(self, code, domain, people):
        hr_done = pay_done = emp_done = mgr_done = False
        managers = {str(p['emp'].id) for p in people} & set(
            str(m) for m in Employee.objects.filter(pk__in=[p['emp'].id for p in people]).values_list('id', flat=True))
        heads = set(OrgUnit.objects.filter(company_id=people[0]['emp'].company_id).values_list('head_employee_id', flat=True))
        for i, p in enumerate(people):
            e = p['emp']
            roles, label = ['employee'], None
            if i == 0:
                roles, label = ['executive', 'manager'], 'Managing Director (executive view)'
            elif p['unit'] == 'HR' and p['designation'] == 'HR Manager':
                roles, label = ['hr', 'manager'], 'HR manager'
            elif p['unit'] == 'FIN' and p['designation'] == 'Finance Manager':
                roles, label = ['payroll_admin', 'manager'], 'Finance manager (payroll)'
            elif e.id in heads:
                roles = ['manager']
                if not mgr_done:
                    label, mgr_done = 'Department head (approves their team)', True
            elif not emp_done and p['grade'] in ('L1', 'L2'):
                label, emp_done = 'Worker (own attendance, leave, payslips)', True
            create_user(company_id=str(e.company_id), email=e.email, name=e.name_en, password=self.password, roles=roles,
                        employee_id=str(e.id))
            p['user'] = AppUser.objects.get(email=e.email)
            if label:
                self.logins.append((e.email, f'{code}: {label}'))
        del managers, hr_done, pay_done

    # ------------------------------------------------------------------ leave through approvals
    def _leave(self, code, people, hr_actor):
        from hajiri.leave.services import adjust, create_request, run_accrual
        from hajiri.workflow.service import decide, instance_for_object
        cid = hr_actor.company_id
        types = {t.code: t for t in LeaveType.objects.for_company(cid)}
        run_accrual(hr_actor)
        # Opening balances as a company that has run for years would have them (carried forward and this year's sick
        # leave), entered through HR's audited adjustment. Nobody on probation gets any.
        for p in people:
            e = p['emp']
            if e.probation_end and e.probation_end > self.today:
                continue
            when = max(e.join_date, self.today - timedelta(days=120)).isoformat()
            for tcode, lo, hi, kind in (('HOME', 4, 22, 'carry_forward'), ('SICK', 5, 12, 'allocation')):
                if tcode in types:
                    adjust(hr_actor, {'employeeId': str(e.id), 'leaveTypeId': str(types[tcode].id), 'deltaDays': RNG.randint(lo, hi),
                                      'reason': 'Opening balance brought from the previous system', 'effectiveDate': when,
                                      'kind': kind})
        pick = [t for t in ('SICK', 'HOME', 'CASUAL') if t in types] or list(types)[:2]
        taken: dict[str, set] = {}
        candidates = [p for p in people[1:] if 'user' in p]
        RNG.shuffle(candidates)
        for n, p in enumerate(candidates[: max(10, len(candidates) // 2)]):
            start = self.today + timedelta(days=RNG.randint(-35, 18))
            if start.weekday() == 5:
                start += timedelta(days=1)
            end = start + timedelta(days=RNG.choice([0, 0, 1, 2]))
            body = {'leaveTypeId': str(types[RNG.choice(pick)].id), 'from': start.isoformat(), 'to': end.isoformat(),
                    'reason': RNG.choice(LEAVE_REASONS)}
            me = auth._user_in(p['user'], cid)
            try:
                r = create_request(me, body)
            except Exception:  # noqa: BLE001 - a balance or rule refused it: try the next person
                continue
            inst = instance_for_object('leave_request', r['id'])
            if not inst or inst['state'] != 'pending':
                continue
            if end < self.today or (start <= self.today and RNG.random() < 0.7) or (start > self.today and RNG.random() < 0.35):
                decision = 'reject' if RNG.random() < 0.12 else 'approve'
                try:
                    decide(hr_actor, inst['id'], decision, reason='Approved' if decision == 'approve' else 'Peak production week')
                except Exception:  # noqa: BLE001 - left waiting, which is realistic too
                    continue
                if decision == 'approve':
                    d = start
                    while d <= end:
                        taken.setdefault(str(p['emp'].id), set()).add(d)
                        d += timedelta(days=1)
        return taken

    def _fixes(self, code, people):
        """A few people ask to fix a day they forgot to clock out (left waiting for their manager)."""
        from hajiri.db.models import AttendanceDay
        from hajiri.regularisation.services import create_request
        cid = str(people[0]['emp'].company_id)
        by_emp = {str(p['emp'].id): p for p in people if 'user' in p}
        days = (AttendanceDay.objects.for_company(cid).filter(status='Incomplete', employee_id__in=list(by_emp),
                                                              local_date__gte=self.today - timedelta(days=20),
                                                              local_date__lt=self.today)
                .order_by('-local_date').values_list('employee_id', 'local_date', 'shift__end_time')[:5])
        for eid, day, end in days:
            p = by_emp[str(eid)]
            me = auth._user_in(p['user'], cid)
            out = f"{day.isoformat()}T{(end or time(17)).strftime('%H:%M')}:00+05:45"
            try:
                create_request(me, {'localDate': day.isoformat(), 'kind': 'missed_punch', 'punchTime': out,
                                    'punchDirection': 'out', 'reason': 'Forgot to clock out; left at the usual time'})
            except Exception:  # noqa: BLE001 - a rule refused it (night shift, limit): skip
                continue

    # ------------------------------------------------------------------ clock-ins and attendance
    def _attendance(self, code, people, leave_days):
        from hajiri.attendance.service import recompute_day
        from hajiri.punch.services import ensure_pseudo_device
        cid = str(people[0]['emp'].company_id)
        device = Device.objects.get(pk=ensure_pseudo_device(cid, 'MOBILE')['id'])
        now = datetime.now(NPT)
        rows, pairs = [], []
        for p in people:
            e, shift = p['emp'], p['shift']
            habit = RNG.random()                      # most are punctual; a few are often late or leave early
            start_day = max(e.join_date, self.today - timedelta(days=ATTENDANCE_DAYS))
            d = start_day
            while d <= self.today:
                pairs.append((str(e.id), d.isoformat()))
                if d.weekday() == 5 or d in leave_days.get(str(e.id), set()):
                    d += timedelta(days=1)
                    continue
                r = RNG.random()
                if r < 0.03:                          # absent without leave
                    d += timedelta(days=1)
                    continue
                late = RNG.randint(12, 45) if (habit > 0.85 and RNG.random() < 0.5) or RNG.random() < 0.06 else RNG.randint(-12, 6)
                t_in = _at(d, shift.start_time, late)
                end_day = d + timedelta(days=1) if shift.end_time <= shift.start_time else d
                early = RNG.randint(20, 70) if (habit < 0.05 and RNG.random() < 0.4) else 0
                extra = RNG.randint(30, 150) if (p['ot'] and RNG.random() < 0.15) else RNG.randint(0, 15)
                t_out = _at(end_day, shift.end_time, extra - early)
                punches = [(t_in, 'in')]
                if t_out <= now and RNG.random() > 0.02:      # a few forget to clock out
                    punches.append((t_out, 'out'))
                for at, direction in punches:
                    if at > now:
                        continue
                    rows.append(PunchEvent(
                        employee=e, device=device, device_sn=device.serial_no, vendor=device.vendor, device_user_pin=e.emp_code,
                        punched_at=at, device_local_time=at.strftime('%Y-%m-%d %H:%M:%S'), local_date=d, direction=direction,
                        verify_mode='mobile', source='mobile', raw={'seed': 'hulas'},
                        idempotency_key=f'seed|{e.id}|{at.isoformat()}|{direction}'))
                d += timedelta(days=1)
        PunchEvent.objects.bulk_create(rows, batch_size=2000)
        for i, (eid, day) in enumerate(pairs):
            recompute_day(eid, day)
            if i and i % 1000 == 0:
                self.stdout.write(f'  {i}/{len(pairs)} days counted')

    # ------------------------------------------------------------------ the rest
    def _announcements(self, actor):
        from hajiri.engage.services import post_announcement
        for title, body in ANNOUNCEMENTS:
            post_announcement(actor, {'title': title, 'body': body, 'pinned': title.startswith('Safety')})

    def _payroll(self, code, actor):
        """Last BS month's regular pay run, calculated (left for HR to review, approve and lock)."""
        from engines.bs_calendar import ad_to_bs
        from hajiri.payroll.services import compute, create_period, create_run, run_lock_attendance
        try:
            bs = ad_to_bs(self.today.isoformat())
            y, m = (bs.year, bs.month - 1) if bs.month > 1 else (bs.year - 1, 12)
            period = create_period(actor, {'bsYear': y, 'bsMonth': m})['period']
            run = create_run(actor, {'periodId': period['id'], 'runType': 'regular'})
            run_id = run.get('id') or run.get('run', {}).get('id')
            run_lock_attendance(actor, run_id)                 # last month's attendance is closed for payroll
            compute(actor, run_id, None)
            self.stdout.write(f'  {code}: pay run for BS {y}-{m:02d} calculated')
        except Exception as e:  # noqa: BLE001 - payroll is a bonus; the rest of the demo stands without it
            self.stdout.write(self.style.WARNING(f'  {code}: pay run not calculated ({e})'))

    def _summary(self, people):
        total = sum(len(v) for v in people.values())
        self.stdout.write(self.style.SUCCESS(f'Hulas Group demo ready: 3 companies, {total} people, every person has a login.'))
        self.stdout.write('Logins to start with (all use the demo password):')
        for email, label in self.logins:
            self.stdout.write(f'  {email:42} {label}')

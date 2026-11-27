"""Seed a complete, repeatable three-company demo org chart without deleting unrelated data.

`--reset` first removes only the rows this command created (marked demo employees, accounts and leave reasons), then
rebuilds them. Nothing outside the demo group is touched. Without `--reset`, a rerun only inserts what is missing.
"""
from __future__ import annotations

import getpass
import hashlib
import os
from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from psycopg.types.range import DateRange

from hajiri.company_settings.seed import seed_defaults
from hajiri.core import auth
from hajiri.core.companies import create_group_company
from hajiri.core.auth import create_user
from hajiri.core.crypto import password_policy_error
from hajiri.db.models import (
    AppUser,
    AttendanceDay,
    Branch,
    Company,
    CompanyGroup,
    Employee,
    EmployeeAssignment,
    GroupMember,
    LeaveLedger,
    LeaveRequest,
    LeaveType,
    OrgUnit,
    Session,
    Shift,
    ShiftAssignment,
)

COMPANIES = (
    ('NORTHSTAR', 'Northstar Manufacturing Pvt. Ltd.'),
    ('SOUTHSTAR', 'Southstar Trading Pvt. Ltd.'),
)

# Full reporting chain, repeated in every company: Chairman -> MD -> CEO -> CxOs -> department heads -> senior ->
# officer -> intern. One person is left exited to show the leaver state.
ORG = (
    ('CHAIR', 'Bishnu Prasad Sharma', 'male', 'Chairman', 'L8', 'EXEC', None, 'normal'),
    ('MD', 'Sarita Kumari Shrestha', 'female', 'Managing Director', 'L7', 'EXEC', 'CHAIR', 'normal'),
    ('CEO', 'Aarav Sharma', 'male', 'Chief Executive Officer', 'L7', 'EXEC', 'MD', 'normal'),
    ('CFO', 'Nisha Karki', 'female', 'Chief Financial Officer', 'L6', 'FIN', 'CEO', 'normal'),
    ('CTO', 'Prabin Gurung', 'male', 'Chief Technology Officer', 'L6', 'ITD', 'CEO', 'normal'),
    ('COO', 'Rina Tamang', 'female', 'Chief Operating Officer', 'L6', 'OPSD', 'CEO', 'normal'),
    ('CHRO', 'Suman Rai', 'male', 'Chief Human Resources Officer', 'L6', 'HRD', 'CEO', 'normal'),
    ('ACC_HEAD', 'Mina Thapa', 'female', 'Head of Accounts', 'L5', 'ACC', 'CFO', 'late'),
    ('HR_HEAD', 'Kiran Lama', 'male', 'Head of HR', 'L5', 'HR', 'CHRO', 'early'),
    ('IT_HEAD', 'Anita Shrestha', 'female', 'Head of IT', 'L5', 'ENG', 'CTO', 'normal'),
    ('OPS_HEAD', 'Bikash Magar', 'male', 'Head of Operations', 'L5', 'OPS', 'COO', 'normal'),
    ('SALES_HEAD', 'Sita Gurung', 'female', 'Head of Sales', 'L5', 'SALES', 'CEO', 'normal'),
    ('ADMIN_HEAD', 'Raju Bista', 'male', 'Head of Administration', 'L5', 'ADMIN', 'CEO', 'normal'),
    ('PROC_HEAD', 'Dawa Sherpa', 'male', 'Head of Procurement', 'L5', 'PROC', 'COO', 'normal'),
    ('SENIOR_ACCOUNTANT', 'Pema Sherpa', 'female', 'Senior Accountant', 'L4', 'ACC', 'ACC_HEAD',
     'incomplete_attendance'),
    ('ACCOUNTANT', 'Tenzin Lama', 'male', 'Accountant', 'L3', 'ACC', 'SENIOR_ACCOUNTANT', 'normal'),
    ('ACC_INTERN', 'Sangam Rai', 'male', 'Accounts Intern', 'INTERN', 'ACC', 'ACCOUNTANT', 'half_day'),
    ('SENIOR_HR', 'Sabina Karki', 'female', 'Senior HR Officer', 'L4', 'HR', 'HR_HEAD', 'normal'),
    ('HR_OFFICER', 'Bibek Shrestha', 'male', 'HR Officer', 'L3', 'HR', 'SENIOR_HR', 'normal'),
    ('HR_INTERN', 'Samriddhi Thapa', 'female', 'HR Intern', 'INTERN', 'HR', 'HR_OFFICER', 'incomplete_profile'),
    ('SENIOR_ENGINEER', 'Abinash Gurung', 'male', 'Senior Software Engineer', 'L4', 'ENG', 'IT_HEAD', 'normal'),
    ('SOFTWARE_ENGINEER', 'Nikita Tamang', 'female', 'Software Engineer', 'L3', 'ENG', 'SENIOR_ENGINEER', 'normal'),
    ('IT_INTERN', 'Aashish Lama', 'male', 'IT Intern', 'INTERN', 'ENG', 'SOFTWARE_ENGINEER', 'on_leave'),
    ('SENIOR_OPS', 'Kabita Rai', 'female', 'Senior Operations Executive', 'L4', 'OPS', 'OPS_HEAD', 'normal'),
    ('OPS_EXEC', 'Dipesh Bista', 'male', 'Operations Executive', 'L3', 'OPS', 'SENIOR_OPS', 'absent'),
    ('OPS_INTERN', 'Roshani Magar', 'female', 'Operations Intern', 'INTERN', 'OPS', 'OPS_EXEC', 'normal'),
    ('SALES_EXEC', 'Sanjay Gurung', 'male', 'Sales Executive', 'L3', 'SALES', 'SALES_HEAD', 'wfh'),
    ('ADMIN_ASSISTANT', 'Anjana Shrestha', 'female', 'Administration Assistant', 'L3', 'ADMIN', 'ADMIN_HEAD',
     'weekly_off'),
    ('PROC_OFFICER', 'Yogesh Thapa', 'male', 'Procurement Officer', 'Trainee', 'PROC', 'PROC_HEAD', 'probation'),
    ('EXEC_ASSISTANT', 'Rupa Karki', 'female', 'Executive Assistant to CEO', 'L3', 'EXEC', 'CEO', 'normal'),
    ('FORMER_RECEPTIONIST', 'Smriti Lama', 'female', 'Former Receptionist', 'L3', 'ADMIN', 'ADMIN_HEAD', 'exited'),
)

# code, label, parent unit, head employee code
UNITS = (
    ('EXEC', 'Executive', None, 'CEO'),
    ('FIN', 'Finance & Accounts', 'EXEC', 'CFO'),
    ('ACC', 'Accounts', 'FIN', 'ACC_HEAD'),
    ('HRD', 'Human Resources', 'EXEC', 'CHRO'),
    ('HR', 'HR Operations', 'HRD', 'HR_HEAD'),
    ('ITD', 'Technology', 'EXEC', 'CTO'),
    ('ENG', 'Engineering', 'ITD', 'IT_HEAD'),
    ('OPSD', 'Operations', 'EXEC', 'COO'),
    ('OPS', 'Operations Delivery', 'OPSD', 'OPS_HEAD'),
    ('SALES', 'Sales', 'EXEC', 'SALES_HEAD'),
    ('ADMIN', 'Administration', 'EXEC', 'ADMIN_HEAD'),
    ('PROC', 'Procurement', 'EXEC', 'PROC_HEAD'),
)

GRADE_DAYS = {'L8': 1600, 'L7': 1400, 'L6': 1100, 'L5': 800, 'L4': 500, 'L3': 250, 'INTERN': 20, 'Trainee': 14}
EMP_PREFIX = 'ORG-'
LEGACY_EMP_CODES = ('HR001', 'MGR001', *tuple(f'EMP{i:03d}' for i in range(1, 13)))

# Old and new demo logins; only these accounts are removed by --reset.
DEMO_EMAILS = (
    'group.hr@demo.test', 'group.executive@demo.test', 'recruiter@demo.test',
    'manager@northstar.demo.test', 'employee@northstar.demo.test', 'attendance@northstar.demo.test',
    'ceo@northstar.demo.test', 'cto@northstar.demo.test', 'accounts.head@northstar.demo.test',
    'ops.manager@northstar.demo.test', 'hr@southstar.demo.test', 'payroll@southstar.demo.test',
    'cfo@southstar.demo.test', 'hr.head@southstar.demo.test', 'it.lead@southstar.demo.test',
)

# email, display name, home company (None = the --company root), roles, employee code, group role
ACCOUNTS = (
    ('group.hr@demo.test', 'Demo Group HR', None, ['hr'], None, 'group_hr'),
    ('group.executive@demo.test', 'Demo Group Executive', None, ['executive'], None, 'group_executive'),
    ('ceo@northstar.demo.test', 'Northstar CEO', 'NORTHSTAR', ['executive'], 'CEO', None),
    ('cfo@southstar.demo.test', 'Southstar CFO', 'SOUTHSTAR', ['payroll_admin'], 'CFO', None),
    ('cto@northstar.demo.test', 'Northstar CTO', 'NORTHSTAR', ['attendance_admin'], 'CTO', None),
    ('hr.head@southstar.demo.test', 'Southstar HR Head', 'SOUTHSTAR', ['hr'], 'HR_HEAD', None),
    ('accounts.head@northstar.demo.test', 'Northstar Accounts Head', 'NORTHSTAR', ['payroll_admin'], 'ACC_HEAD', None),
    ('ops.manager@northstar.demo.test', 'Northstar Operations Manager', 'NORTHSTAR', ['manager'], 'OPS_HEAD', None),
    ('it.lead@southstar.demo.test', 'Southstar IT Lead', 'SOUTHSTAR', ['manager'], 'IT_HEAD', None),
    ('recruiter@demo.test', 'Demo Recruiter', None, ['recruiter'], None, None),
    ('employee@northstar.demo.test', 'Northstar Engineer', 'NORTHSTAR', ['employee'], 'SOFTWARE_ENGINEER', None),
)
ACCOUNT_EMAILS = tuple(a[0] for a in ACCOUNTS)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return timezone.make_aware(datetime.combine(day, time(hour, minute)), timezone.get_current_timezone())


class Command(BaseCommand):
    help = 'Seed a complete three-company demo org chart, roles, attendance and leave scenarios.'

    def add_arguments(self, parser):
        parser.add_argument('--company', default='DEMO', help='Existing home company to include in the group.')
        parser.add_argument('--admin-email', default='admin@example.com',
                            help='Existing active company admin who will administer the demo group.')
        parser.add_argument('--reset', action='store_true',
                            help='Remove only the demo rows created earlier by this command, then rebuild them.')

    def handle(self, *args, **options):
        root = Company.objects.filter(code=options['company']).select_related('group').first()
        if root is None:
            raise CommandError(f"Company {options['company']} does not exist.")
        admin = AppUser.objects.filter(email__iexact=options['admin_email'], company_id=root.id,
                                       status=AppUser.Status.ACTIVE).first()
        if admin is None or 'admin' not in admin.roles:
            raise CommandError(f"An active admin account for {root.code} was not found.")
        if root.group_id and root.group.code != f'{root.code}-GRP':
            raise CommandError(
                f'{root.code} already belongs to another group ({root.group.code}); refusing to change that group.'
            )

        password = self._password_for_new_accounts(force=options['reset'])
        created = {'companies': 0, 'employees': 0, 'attendance': 0, 'leave': 0, 'accounts': 0}
        with transaction.atomic():
            if options['reset']:
                removed = self._reset(root)
                self.stdout.write(f'Cleared previous demo data: {removed} rows.')
            companies, group = self._companies(root, admin, created)
            by_code = {}
            by_scenario = {}
            for code, company in companies.items():
                people, scenarios = self._employees(company, created)
                by_code[code], by_scenario[code] = people, scenarios
            self._attendance_and_leave(companies, by_scenario, admin, created)
            created['accounts'] = self._accounts(companies, by_code, group, admin, password)

        self.stdout.write(self.style.SUCCESS(
            'Demo dataset ready: '
            f'{len(companies)} companies ({created["companies"]} new), '
            f'{sum(len(v) for v in by_code.values())} employees ({created["employees"]} new), '
            f'{created["attendance"]} attendance scenarios, '
            f'{created["leave"]} leave requests, {created["accounts"]} login accounts created.'
        ))
        self.stdout.write('Reporting chain: Chairman > Managing Director > CEO > CFO/CTO/COO/CHRO > department heads '
                          '> senior officers > officers > interns.')
        self.stdout.write('All demo login accounts use the password entered for this command.')

    def _password_for_new_accounts(self, *, force: bool = False) -> str:
        missing = [email for email in ACCOUNT_EMAILS if not AppUser.objects.filter(email__iexact=email).exists()]
        if not missing and not force:
            return ''

        password = os.environ.get('HAJIRI_DEMO_PASSWORD')
        if password is None:
            password = getpass.getpass('One password for all demo login accounts: ')
            confirmation = getpass.getpass('Confirm demo password: ')
            if password != confirmation:
                raise CommandError('Passwords did not match; no demo data was inserted.')
        if not password:
            raise CommandError('The demo password cannot be empty.')

        for email in missing or ACCOUNT_EMAILS:
            name = email.split('@', 1)[0].replace('.', ' ').replace('_', ' ')
            error = password_policy_error(password, context=(email, name))
            if error:
                raise CommandError(f'Demo password does not meet policy: {error}')
        return password

    def _reset(self, root) -> int:
        """Delete exactly the rows created by earlier runs of this demo command."""
        codes = [root.code, *(code for code, _ in COMPANIES)]
        demo_codes = {f'{EMP_PREFIX}{code}' for code, *_ in ORG} | set(LEGACY_EMP_CODES)
        employees = list(Employee.objects.filter(company__code__in=codes, emp_code__in=demo_codes))
        employee_ids = [e.pk for e in employees]
        removed = 0

        # Accounts first: app_user.employee and session.user have NO ACTION foreign keys.
        removed += Session.objects.filter(user__email__in=DEMO_EMAILS).delete()[0]
        removed += AppUser.objects.filter(email__in=DEMO_EMAILS).delete()[0]

        # HR rows that point at the demo employees (approved leave also posts a ledger row).
        removed += LeaveLedger.objects.filter(employee_id__in=employee_ids).delete()[0]
        removed += LeaveRequest.objects.filter(employee_id__in=employee_ids).delete()[0]
        removed += AttendanceDay.objects.filter(employee_id__in=employee_ids).delete()[0]
        removed += ShiftAssignment.objects.filter(employee_id__in=employee_ids).delete()[0]
        removed += EmployeeAssignment.objects.filter(employee_id__in=employee_ids).delete()[0]

        # Branch/org-unit heads point at employees; clear them before removing the people.
        removed += Branch.objects.filter(head_employee_id__in=employee_ids).update(head_employee=None)
        removed += OrgUnit.objects.filter(head_employee_id__in=employee_ids).update(head_employee=None)
        removed += Employee.objects.filter(pk__in=employee_ids).delete()[0]

        # Org scaffolding is rebuilt from UNITS. Clear the self-reference first (NO ACTION FK).
        removed += OrgUnit.objects.filter(company__code__in=codes).update(parent=None)
        removed += OrgUnit.objects.filter(company__code__in=codes).delete()[0]
        removed += Branch.objects.filter(company__code__in=codes).delete()[0]
        removed += Shift.objects.filter(company__code__in=codes).delete()[0]
        return removed

    def _companies(self, root, admin, created):
        actor = auth._user_in(admin, str(root.id))
        if actor is None:
            raise CommandError(f'Could not load the admin account for {root.code}.')
        codes = {root.code: root}
        group_created = False
        group = root.group
        for code, name in COMPANIES:
            company = Company.objects.filter(code=code).first()
            if company is not None:
                if group is None or company.group_id != group.id:
                    raise CommandError(f'{code} already exists outside the {root.code} demo group.')
                seed_defaults(str(company.id))
                codes[code] = company
                continue

            result = create_group_company(actor, {'code': code, 'name_en': name})
            company = Company.objects.get(pk=result['id'])
            created['companies'] += 1
            codes[code] = company
            if group is None:
                group = CompanyGroup.objects.get(pk=company.group_id)
                group.name_en = 'Demo Sister Companies'
                group.save(update_fields=['name_en'])
                group_created = True
            admin.refresh_from_db()
            actor = auth._user_in(admin, str(root.id))
            if actor is None:
                raise CommandError(f'Could not reload the admin account for {root.code}.')

        if group is None:
            raise CommandError('The demo company group could not be created.')
        if group_created:
            self.stdout.write('Created a new group and attached the existing company.')
        return codes, group

    def _employees(self, company, created):
        today = timezone.localdate()
        branch, _ = Branch.objects.get_or_create(
            company=company, code='HQ',
            defaults={'name_en': f'{company.name_en} - Main Office', 'address': 'Kathmandu, Nepal'},
        )
        shift, _ = Shift.objects.get_or_create(
            company=company, code='DAY',
            defaults={
                'name_en': 'Day shift', 'start_time': time(9), 'end_time': time(17),
                'grace_in_min': 10, 'grace_out_min': 5, 'break_minutes': 60,
            },
        )
        units = {}
        for code, label, _, _ in UNITS:
            units[code], _ = OrgUnit.objects.get_or_create(
                company=company, code=code,
                defaults={'branch': branch, 'kind': OrgUnit.Kind.DEPARTMENT, 'name_en': label},
            )

        people, scenarios = {}, {}
        for index, (code, name, gender, title, grade, unit, manager, scenario) in enumerate(ORG, start=1):
            incomplete = scenario == 'incomplete_profile'
            exited = scenario == 'exited'
            probation = scenario == 'probation'
            join_days = 400 if exited else GRADE_DAYS[grade]
            employee, was_created = Employee.objects.get_or_create(
                company=company, emp_code=f'{EMP_PREFIX}{code}',
                defaults={
                    'name_en': name,
                    'gender': gender,
                    'dob': None if incomplete else date(1985 + index % 15, 5, 14),
                    'join_date': today - timedelta(days=join_days),
                    'exit_date': today - timedelta(days=3) if exited else None,
                    'status': Employee.Status.EXITED if exited else Employee.Status.ACTIVE,
                    'designation': None if incomplete else title,
                    'grade': None if incomplete else grade,
                    'phone': None if incomplete else f'+977-980000{index:04d}',
                    'email': None if incomplete else f'{EMP_PREFIX}{code}.{company.code.lower()}@example.test',
                    'probation_end': today + timedelta(days=76) if probation else None,
                    'work_from_home': scenario == 'wfh',
                },
            )
            created['employees'] += int(was_created)
            people[code] = employee
            scenarios.setdefault(scenario, employee)

        for unit in units.values():
            OrgUnit.objects.filter(pk=unit.pk).update(parent=None)
        for code, _, parent_code, _ in UNITS:
            if parent_code:
                OrgUnit.objects.filter(pk=units[code].pk).update(parent=units[parent_code])
        for code, _, _, head_code in UNITS:
            OrgUnit.objects.filter(pk=units[code].pk).update(head_employee=people[head_code])
        Branch.objects.filter(pk=branch.pk).update(head_employee=people['CEO'])

        for code, name, gender, title, grade, unit, manager, scenario in ORG:
            if scenario == 'exited':
                continue
            EmployeeAssignment.objects.get_or_create(
                employee=people[code],
                valid=DateRange(date(2020, 1, 1), None),
                defaults={
                    'branch': branch, 'org_unit': units[unit],
                    'manager': people[manager] if manager else None,
                    'employment_type': 'regular',
                    'probation_end': people[code].probation_end,
                },
            )
            ShiftAssignment.objects.get_or_create(
                employee=people[code], valid=DateRange(date(2020, 1, 1), None),
                defaults={'shift': shift},
            )
        return people, scenarios

    def _attendance_and_leave(self, companies, by_scenario, admin, created):
        today = timezone.localdate()
        # Worked minutes exclude the break; late/early are measured after the shift grace windows.
        attendance_scenarios = {
            'normal': (AttendanceDay.Status.PRESENT, 9, 0, 17, 0, 60, 420, 0, 0, []),
            'late': (AttendanceDay.Status.PRESENT, 9, 38, 17, 0, 60, 382, 28, 0, ['late']),
            'early': (AttendanceDay.Status.PRESENT, 9, 0, 15, 50, 60, 350, 0, 65, ['early_departure']),
            'incomplete_attendance': (AttendanceDay.Status.INCOMPLETE, 9, 12, None, None, 0, 0, 2, 0,
                                      ['missing_checkout']),
            'incomplete_profile': (AttendanceDay.Status.PRESENT, 9, 5, 17, 0, 60, 415, 0, 0, []),
            'on_leave': (AttendanceDay.Status.ON_LEAVE, None, None, None, None, 0, 0, 0, 0, []),
            'absent': (AttendanceDay.Status.ABSENT, None, None, None, None, 0, 0, 0, 0, []),
            'wfh': (AttendanceDay.Status.WFH, 9, 0, 17, 0, 60, 420, 0, 0, ['work_from_home']),
            'half_day': (AttendanceDay.Status.HALF_DAY, 9, 0, 13, 0, 60, 180, 0, 0, ['half_day']),
            'weekly_off': (AttendanceDay.Status.WEEKLY_OFF, None, None, None, None, 0, 0, 0, 0, []),
            'probation': (AttendanceDay.Status.PRESENT, 9, 3, 17, 0, 60, 417, 0, 0, []),
        }

        for code, company in companies.items():
            shift = Shift.objects.get(company=company, code='DAY')
            for scenario, details in attendance_scenarios.items():
                employee = by_scenario[code][scenario]
                status, in_hour, in_minute, out_hour, out_minute, break_min, worked, late, early, flags = details
                first_in = _at(today, in_hour, in_minute) if in_hour is not None else None
                last_out = _at(today, out_hour, out_minute) if out_hour is not None else None
                key = f'{company.code}:{employee.emp_code}:{today.isoformat()}:{status}'
                _, was_created = AttendanceDay.objects.get_or_create(
                    employee=employee, local_date=today, version=1,
                    defaults={
                        'shift': shift, 'status': status, 'first_in': first_in, 'last_out': last_out,
                        'worked_min': worked, 'break_min': break_min, 'late_min': late, 'early_min': early,
                        'flags': flags, 'inputs_hash': hashlib.sha256(key.encode()).hexdigest(),
                    },
                )
                created['attendance'] += int(was_created)

            sick = LeaveType.objects.get(company=company, code='SICK')
            leave_cases = (
                (by_scenario[code]['on_leave'], today, today, 'approved', '[DEMO] Approved leave today'),
                (by_scenario[code]['normal'], today + timedelta(days=5), today + timedelta(days=6),
                 'pending', '[DEMO] Pending leave request'),
                (by_scenario[code]['late'], today - timedelta(days=8), today - timedelta(days=8),
                 'rejected', '[DEMO] Rejected leave request'),
            )
            for employee, start, end, status, reason in leave_cases:
                _, was_created = LeaveRequest.objects.get_or_create(
                    employee=employee, from_date=start, to_date=end, reason=reason,
                    defaults={
                        'leave_type': sick, 'days_requested': (end - start).days + 1, 'status': status,
                        'created_by_id': admin.id,
                        'decided_at': timezone.now() if status != 'pending' else None,
                    },
                )
                created['leave'] += int(was_created)

    def _accounts(self, companies, by_code, group, admin, password):
        home = next(iter(companies))  # the root company passed with --company
        created = 0
        for email, name, company_code, roles, employee_code, group_role in ACCOUNTS:
            company = companies[company_code or home]
            employee = by_code[company.code][employee_code] if employee_code else None
            user = AppUser.objects.filter(email__iexact=email).first()
            if user is None:
                create_user(
                    company_id=str(company.id), email=email, name=name, password=password, roles=roles,
                    employee_id=str(employee.id) if employee else None, actor_id=str(admin.id),
                )
                user = AppUser.objects.get(email__iexact=email)
                created += 1
            elif user.company_id != company.id or list(user.roles) != roles:
                raise CommandError(f'{email} already exists with different company access; refusing to alter it.')
            if group_role:
                GroupMember.objects.update_or_create(
                    user=user, group=group,
                    defaults={'roles': [group_role], 'created_by_id': admin.id},
                )
        return created

"""
The built-in letters, written as complete documents for the document editor: letterhead (logo, company name,
address, PAN), reference and date, the recipient, the subject, the body, the closing and signature lines. Details
are <span data-field="..."> chips (filled in for the employee); signature lines are plain text that the signing
fields are placed on.

Wording is general HR practice in Nepal. Statutory figures are never stated here; letters refer to "the Labour Act
2074 and the company's policies" instead. HR edits any of it under Documents → Templates.
"""
from __future__ import annotations


def f(key: str) -> str:
    return f'<span data-field="{key}"></span>'


LINE = '______________________________'
SHORT = '____________________'

HEADER = (
    '<table data-sign="1"><tbody><tr>'
    f'<td><p>{f("company.logo")}</p></td>'
    f'<td><p style="text-align: right"><strong>{f("company.name")}</strong><br>{f("company.address")}<br>'
    f'PAN: {f("company.pan")}</p></td>'
    '</tr></tbody></table><hr>'
    '<table data-sign="1"><tbody><tr>'
    f'<td><p>Ref: <strong>{f("ref_no")}</strong></p></td>'
    f'<td><p style="text-align: right">Date: <strong>{f("today")}</strong></p></td>'
    '</tr></tbody></table>'
)

TO_EMPLOYEE = (
    f'<p><strong>{f("employee.title")} {f("employee.name")}</strong><br>{f("designation")}, {f("department")}<br>'
    f'Employee code: {f("employee.code")}</p>'
)


def subject(text: str) -> str:
    return f'<h3 style="text-align: center"><u>Subject: {text}</u></h3>'


def signatures(left_heading: str = 'For ' + f('company.name'), right: bool = True,
               right_heading: str = 'Accepted by') -> str:
    left = (f'<p><strong>{left_heading}</strong></p>'
            f'<p>{LINE}<br>{f("signatory.name")}<br>{f("signatory.title")}</p>')
    if not right:
        return f'<p>Yours sincerely,</p>{left}'
    rgt = (f'<p><strong>{right_heading}</strong></p>'
           f'<p>{LINE}<br>{f("employee.name")}<br>Date: {SHORT}</p>')
    return f'<p>Yours sincerely,</p><table data-sign="1"><tbody><tr><td>{left}</td><td>{rgt}</td></tr></tbody></table>'


def letter(subject_text: str, body: str, *, to: str = TO_EMPLOYEE, sign: str | None = None,
           certificate: bool = False) -> str:
    title = (f'<h2 style="text-align: center"><u>{subject_text}</u></h2>' if certificate else subject(subject_text))
    return HEADER + to + title + body + (sign if sign is not None else signatures())


def frame() -> dict:
    """The letterhead and closing every letter shares: a blank letter starts from them, and an older plain-text
    letter opens in the editor inside them."""
    return {'head': HEADER + TO_EMPLOYEE, 'close': signatures(),
            'blank': HEADER + TO_EMPLOYEE + subject('') + f'<p>Dear {f("employee.first_name")},</p><p></p>' + signatures()}


SAMPLES: dict[str, dict] = {
    'appointment': {'subject': 'Letter of appointment', 'body': letter('Letter of appointment', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">We are pleased to appoint you as <strong>{f("designation")}</strong> in the '
        f'{f("department")} department of {f("company.name")}, with effect from <strong>{f("join_date")}</strong>, on the '
        'following terms:</p>'
        '<table><tbody>'
        f'<tr><th><p>Position</p></th><td><p>{f("designation")} (grade {f("grade")})</p></td></tr>'
        f'<tr><th><p>Place of work</p></th><td><p>{f("branch")}</p></td></tr>'
        f'<tr><th><p>Reporting to</p></th><td><p>{f("manager.name")}</p></td></tr>'
        f'<tr><th><p>Employment type</p></th><td><p>{f("employment_type")}</p></td></tr>'
        f'<tr><th><p>Monthly salary</p></th><td><p>{f("salary.gross")} ({f("salary.gross_words")})</p></td></tr>'
        f'<tr><th><p>Probation ends</p></th><td><p>{f("probation_end")}</p></td></tr>'
        '</tbody></table>'
        '<ol>'
        '<li><p>Your salary is paid monthly into your bank account, after the deductions required by law.</p></li>'
        '<li><p>Working hours, leave, holidays and benefits follow the Labour Act 2074, the Labour Rules 2075 and the '
        "company's policies, as amended from time to time.</p></li>"
        "<li><p>During probation your performance will be reviewed; your appointment is confirmed in writing on its "
        'successful completion.</p></li>'
        "<li><p>You will keep the company's information confidential, during and after your employment.</p></li>"
        "<li><p>Either side may end the employment by giving the notice required by law and the company's policies."
        '</p></li>'
        '</ol>'
        '<p style="text-align: justify">Please sign below to accept this appointment. We look forward to working '
        'with you.</p>'))},

    'offer': {'subject': 'Offer of employment', 'body': letter('Offer of employment', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">Further to our discussions, we are pleased to offer you the position of '
        f'<strong>{f("designation")}</strong> in the {f("department")} department of {f("company.name")}.</p>'
        '<table><tbody>'
        f'<tr><th><p>Joining date</p></th><td><p>{f("join_date")}</p></td></tr>'
        f'<tr><th><p>Place of work</p></th><td><p>{f("branch")}</p></td></tr>'
        f'<tr><th><p>Reporting to</p></th><td><p>{f("manager.name")}</p></td></tr>'
        f'<tr><th><p>Monthly salary</p></th><td><p>{f("salary.gross")} ({f("salary.gross_words")})</p></td></tr>'
        f'<tr><th><p>Annual salary</p></th><td><p>{f("salary.annual")}</p></td></tr>'
        f'<tr><th><p>Probation ends</p></th><td><p>{f("probation_end")}</p></td></tr>'
        '</tbody></table>'
        '<p style="text-align: justify">This offer depends on satisfactory reference checks and the documents HR '
        'asks for (citizenship certificate, academic certificates and previous experience letters). An appointment '
        'letter with the full terms is issued on your first day.</p>'
        '<p style="text-align: justify">Please sign below to accept this offer before your joining date.</p>'))},

    'confirmation': {'subject': 'Confirmation of employment', 'body': letter('Confirmation of employment', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">We are pleased to inform you that you have completed your probation '
        f'successfully. Your employment as <strong>{f("designation")}</strong> in the {f("department")} department is '
        f'confirmed with effect from <strong>{f("probation_end")}</strong>.</p>'
        '<p style="text-align: justify">All other terms of your appointment remain the same. We thank you for your '
        'work so far and wish you continued success with us.</p>'))},

    'promotion': {'subject': 'Promotion', 'body': letter('Promotion', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">In recognition of your performance and contribution, we are pleased to '
        f'promote you to <strong>{f("designation")}</strong> (grade {f("grade")}) in the {f("department")} '
        'department.</p>'
        '<table><tbody>'
        f'<tr><th><p>New position</p></th><td><p>{f("designation")}</p></td></tr>'
        f'<tr><th><p>Reporting to</p></th><td><p>{f("manager.name")}</p></td></tr>'
        f'<tr><th><p>Monthly salary</p></th><td><p>{f("salary.gross")} ({f("salary.gross_words")})</p></td></tr>'
        '</tbody></table>'
        '<p style="text-align: justify">All other terms of your employment remain the same. Congratulations, and '
        'we look forward to your success in this role.</p>'))},

    'transfer': {'subject': 'Transfer', 'body': letter('Transfer', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">You are transferred to <strong>{f("branch")}</strong>, in the '
        f'{f("department")} department, as {f("designation")}. You will report to {f("manager.name")}.</p>'
        '<p style="text-align: justify">Please hand over your current responsibilities to your manager and report '
        'at the new place of work on the date HR confirms with you. Your salary and other terms remain the same '
        'unless HR tells you otherwise in writing.</p>'))},

    'salary_increment': {'subject': 'Revision of salary', 'body': letter('Revision of salary', (
        f'<p>Dear {f("employee.first_name")},</p>'
        '<p style="text-align: justify">Following the annual review of your performance, we are pleased to revise '
        'your salary as follows:</p>'
        '<table><tbody>'
        f'<tr><th><p>Position</p></th><td><p>{f("designation")} (grade {f("grade")})</p></td></tr>'
        f'<tr><th><p>Revised monthly salary</p></th><td><p>{f("salary.gross")} ({f("salary.gross_words")})</p></td></tr>'
        f'<tr><th><p>Revised annual salary</p></th><td><p>{f("salary.annual")}</p></td></tr>'
        '</tbody></table>'
        '<p style="text-align: justify">All other terms of your employment remain the same. Thank you for your '
        'contribution.</p>'))},

    'experience': {'subject': 'Experience certificate', 'body': letter('Experience certificate', (
        '<p style="text-align: center"><strong>TO WHOM IT MAY CONCERN</strong></p>'
        f'<p style="text-align: justify">This is to certify that <strong>{f("employee.title")} {f("employee.name")}'
        f'</strong> (employee code {f("employee.code")}) worked with {f("company.name")} from {f("join_date")} to '
        f'{f("exit_date")} ({f("service_period")}). At the time of leaving, they held the position of '
        f'<strong>{f("designation")}</strong> in the {f("department")} department.</p>'
        '<p style="text-align: justify">During this time we found them sincere and hard-working. We wish them every '
        'success in the future.</p>'),
        to='', sign=signatures(right=False), certificate=True)},

    'relieving': {'subject': 'Relieving letter', 'body': letter('Relieving letter', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">Further to your resignation, you are relieved from your duties as '
        f'<strong>{f("designation")}</strong> in the {f("department")} department of {f("company.name")} at the end '
        f'of {f("exit_date")}, your last working day.</p>'
        '<p style="text-align: justify">Your final settlement is made as per the company\'s policies once the '
        'clearance is complete. We thank you for your service and wish you well.</p>'),
        sign=signatures(right=False))},

    'salary_certificate': {'subject': 'Salary certificate', 'body': letter('Salary certificate', (
        '<p style="text-align: center"><strong>TO WHOM IT MAY CONCERN</strong></p>'
        f'<p style="text-align: justify">This is to certify that <strong>{f("employee.title")} {f("employee.name")}'
        f'</strong> (employee code {f("employee.code")}) has been working with {f("company.name")} since '
        f'{f("join_date")} as <strong>{f("designation")}</strong> in the {f("department")} department.</p>'
        '<table><tbody>'
        f'<tr><th><p>Monthly salary</p></th><td><p>{f("salary.gross")} ({f("salary.gross_words")})</p></td></tr>'
        f'<tr><th><p>Annual salary</p></th><td><p>{f("salary.annual")}</p></td></tr>'
        '</tbody></table>'
        f'<p style="text-align: justify">This certificate is issued at their request for {f("purpose")}.</p>'),
        to=f'<p>{f("addressed_to")}</p>', sign=signatures(right=False), certificate=True)},

    'to_whom_it_may_concern': {'subject': 'To whom it may concern', 'body': letter('To whom it may concern', (
        '<p style="text-align: center"><strong>TO WHOM IT MAY CONCERN</strong></p>'
        f'<p style="text-align: justify">This is to certify that <strong>{f("employee.title")} {f("employee.name")}'
        f'</strong> (employee code {f("employee.code")}) is working with {f("company.name")} as '
        f'<strong>{f("designation")}</strong> in the {f("department")} department since {f("join_date")}.</p>'
        f'<p style="text-align: justify">This letter is issued at their request for {f("purpose")}.</p>'),
        to=f'<p>{f("addressed_to")}</p>', sign=signatures(right=False), certificate=True)},

    'noc': {'subject': 'No objection certificate', 'body': letter('No objection certificate', (
        f'<p style="text-align: justify">This is to certify that <strong>{f("employee.title")} {f("employee.name")}'
        f'</strong> (employee code {f("employee.code")}) is working with {f("company.name")} as '
        f'<strong>{f("designation")}</strong> since {f("join_date")}.</p>'
        f'<p style="text-align: justify">The company has no objection to {f("purpose")}. This certificate does not '
        'change the terms of their employment.</p>'),
        to=f'<p>{f("addressed_to")}</p>', sign=signatures(right=False), certificate=True)},

    'warning': {'subject': 'Warning', 'body': letter('Warning', (
        f'<p>Dear {f("employee.first_name")},</p>'
        f'<p style="text-align: justify">This letter is a formal warning about {f("purpose")}.</p>'
        "<p style=\"text-align: justify\">This goes against the company's code of conduct. You are asked to "
        'correct this immediately. If it happens again, the company may take further action under its policies '
        'and the Labour Act 2074.</p>'
        '<p style="text-align: justify">Please sign below to confirm that you have received this letter. Signing '
        'does not mean you agree; you may reply in writing within seven days.</p>'),
        sign=signatures(right_heading='Received by'))},

    'nda': {'subject': 'Confidentiality and non-disclosure agreement', 'body': letter(
        'Confidentiality and non-disclosure agreement', (
            f'<p style="text-align: justify">This agreement is between <strong>{f("company.name")}</strong> ("the '
            f'Company") and <strong>{f("employee.name")}</strong> ({f("employee.code")}), {f("designation")} ("the '
            'Employee").</p>'
            '<ol>'
            '<li><p>The Employee keeps confidential all information about the Company, its customers, suppliers, '
            'employees, prices, plans and systems learned during the employment.</p></li>'
            '<li><p>The Employee uses that information only for their work, does not copy or remove it except for '
            'their work, and returns it when the employment ends.</p></li>'
            '<li><p>These duties continue after the employment ends, for as long as the information is not public.'
            '</p></li>'
            '<li><p>This agreement is governed by the laws of Nepal.</p></li>'
            '</ol>'),
        to='', sign=signatures(right_heading='The Employee'))},

    'policy_acknowledgement': {'subject': 'Acknowledgement of company policies', 'body': letter(
        'Acknowledgement of company policies', (
            f'<p style="text-align: justify">I, <strong>{f("employee.name")}</strong> ({f("employee.code")}), '
            f'{f("designation")} at {f("company.name")}, confirm that:</p>'
            '<ul>'
            "<li><p>I have received and read the company's policies, including the code of conduct, leave, "
            'attendance and anti-harassment policies.</p></li>'
            '<li><p>I understand them and agree to follow them, as amended from time to time.</p></li>'
            '<li><p>I know whom to ask in HR if anything is unclear.</p></li>'
            '</ul>'),
        to='', sign=signatures(right_heading='Employee'))},
}

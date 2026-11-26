"""
The official public-holiday lists Hajiri ships, one per BS year, with the source of every date.

Only years whose list was read from a Government of Nepal publication are here. BS 2083 comes from the Ministry of
Home Affairs list published in the Nepal Rajpatra (Part 5, Vol 75 No 67, 2082-11-18) and the four later MoHA notices,
exactly as `` section 5 (comparison) and section 7 (sources P1, P5-P8)
record them. The section numbers ("s.2.1a") are that notice's. No date here comes from a commercial calendar.

- An entry with `bs` set has a fixed date. `ad` is the same day in the Gregorian calendar; a test checks that the
  engine converts `bs` to `ad`, so a typo in either fails.
- An entry with `bs=None` is fixed only "on the day" by the notice and waits for a MoHA notice of its date
  (`date_rule` tentative, `status` provisional). It is never given a guessed date.
- `optional` means the day applies only to the employees who elect it (an employee who observes it), never to
  everyone. `gender` limits it to women. `kind` follows the notice's section: s.2.1 national festivals, s.2.2
  community festivals, s.3 women, s.4 educational institutions, s.5 the Kathmandu valley, s.6.1 national days,
  s.6.2 persons with disabilities, s.7.1 jayantis for everyone, s.7.2 jayantis of one community.

Private employers choose their paid public holidays under Labour Act 2074 Sec 41(2); the list is what HR imports and
then reviews. To add a year: transcribe the MoHA list from the Rajpatra with its references and add it to
CATALOG.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from engines.bs_calendar import BsDate, bs_to_ad

# Source documents (07 section 7). The BS dates of the notices are converted with the engine where needed.
RAJPATRA_2083 = 'Nepal Rajpatra Part 5, Vol 75 No 67 (2082-11-18)'
RAJPATRA_2083_URL = 'https://www.moha.gov.np/page/government-and-public-holidays-in-2083'
RAJPATRA_2083_DATE_BS = (2082, 11, 18)


@dataclass(frozen=True)
class Notice:
    """A MoHA notice after the annual list (07 section 7, P5-P8)."""
    ref: str
    url: str
    date_bs: tuple[int, int, int]


NOTICE_BAKAR_EID = Notice('MoHA notice 2083/02/08 (Bakar Eid on Jestha 14)',
                          'https://www.moha.gov.np/page/sa-ra-vajana-ka-b-tha-7', (2083, 2, 8))
NOTICE_MOHAMMAD_JAYANTI = Notice('MoHA notice 2083/05/09 (Mohammad Jayanti on Bhadra 10, Nepali Muslims only)',
                                 'https://www.moha.gov.np/page/sa-ra-vajana-ka-b-tha-sama-bna-thha-sa-cana-37', (2083, 5, 9))
NOTICE_GEN_Z = Notice('MoHA notice 2083/05/18 (Cabinet decision: Gen Z Martyrs\' Day on Bhadra 23 is a nationwide holiday)',
                      'https://www.moha.gov.np/page/sa-ra-vajana-ka-va-tha-sama-bna-thha-sa-cana-75', (2083, 5, 18))
NOTICE_KARTIK_30 = Notice('MoHA notice 2083/07/27 (Kartik 30 a public holiday, the day after Chhath)',
                          'https://www.moha.gov.np/post/sa-ra-vajana-ka-b-tha-sama-bna-thha-sa-cana-38', (2083, 7, 27))

# The Kathmandu valley as a set of districts (07 section 6 item 2: "Kathmandu valley, as a district set").
KATHMANDU_VALLEY = ('Kathmandu', 'Lalitpur', 'Bhaktapur')


@dataclass(frozen=True)
class CatalogEntry:
    key: str                              # stable within the year; also the observance code where elections apply
    name_en: str
    bs: tuple[int, int] | None            # (month, day) in the catalogue's year; None: "on the day", awaiting notice
    ad: str | None
    kind: str                             # Holiday.Kind value
    section: str                          # the Rajpatra notice section(s), as 07 records them
    official_scope: str                   # who the notice gives the day to, as 07 records it
    gender: str = 'all'                   # 'all' or 'female'
    optional: bool = False                # applies only to employees who elect it
    notice: Notice | None = None          # a later MoHA notice that fixed or added the day
    observances: tuple[str, ...] = ()     # observance codes (elections; Sec 41 required days such as may_day)
    disability_only: bool = False         # employees with disabilities (s.6.2)
    districts: tuple[str, ...] = ()       # branch districts the day is limited to
    note: str = ''
    replaces_names: tuple[str, ...] = field(default=())  # names earlier Hajiri lists used for the same day

    @property
    def tentative(self) -> bool:
        return self.bs is None

    def source(self) -> str:
        return 'moha_notice' if self.notice else 'rajpatra'

    def source_ref(self) -> str:
        base = f'{RAJPATRA_2083} {self.section}' if self.section else RAJPATRA_2083
        return f'{self.notice.ref}; {base}' if self.notice else base

    def source_url(self) -> str:
        return self.notice.url if self.notice else RAJPATRA_2083_URL

    def source_date_ad(self) -> str:
        y, m, d = self.notice.date_bs if self.notice else RAJPATRA_2083_DATE_BS
        return bs_to_ad(BsDate(y, m, d))


def _e(key, name, bs, ad, kind, section, scope, **kw) -> CatalogEntry:
    return CatalogEntry(key=key, name_en=name, bs=bs, ad=ad, kind=kind, section=section, official_scope=scope, **kw)


NF, ND, COM, WOM, EDU, REG, DIS, REL, EXTRA = ('national_festival', 'national_day', 'community', 'women', 'education',
                                               'regional', 'disability', 'religion', 'extra_notice')

# BS 2083 (14 Apr 2026 to 13 Apr 2027): 07 section 5, rows 1-43. Rows 5 and 11 (offices open) are not holidays.
HOLIDAYS_2083: tuple[CatalogEntry, ...] = (
    _e('new_year', 'Nepali New Year', (1, 1), '2026-04-14', NF, 's.2.1a', 'All'),
    _e('buddha_jayanti_may_day', 'Buddha Jayanti and Labour Day', (1, 18), '2026-05-01', ND, 's.2.1b, 6.1a, 7.1a', 'All',
       observances=('buddha_jayanti', 'may_day')),
    _e('bakar_eid', 'Bakar Eid', (2, 14), '2026-05-28', NF, 's.2.1th', 'All (s.2.1th says "on the day")',
       notice=NOTICE_BAKAR_EID, note='National holiday; earlier Hajiri lists imported it as optional (07 section 5 row 3).'),
    _e('republic_day', 'Republic Day', (2, 15), '2026-05-29', ND, 's.6.1b', 'All'),
    _e('mohammad_jayanti', "Prophet Muhammad's Birthday", (5, 10), '2026-08-26', REL, 's.7.2b', 'Nepali Muslims only',
       optional=True, notice=NOTICE_MOHAMMAD_JAYANTI, observances=('mohammad_jayanti',),
       note='Applies to employees who elect it; Hajiri never records religion.'),
    _e('janai_purnima', 'Janai Purnima', (5, 12), '2026-08-28', NF, 's.2.1c', 'All', note='Rakshabandhan'),
    _e('gai_jatra_community', 'Gai Jatra (Newar community)', (5, 13), '2026-08-29', COM, 's.2.2a', 'Newar community nationwide',
       optional=True, observances=('gai_jatra',), note='Applies to employees who elect it.'),
    _e('gai_jatra_valley', 'Gai Jatra (Kathmandu valley)', (5, 13), '2026-08-29', REG, 's.5a', 'Kathmandu valley',
       districts=KATHMANDU_VALLEY, note='Kathmandu valley read as the Kathmandu, Lalitpur and Bhaktapur districts.'),
    _e('janmashtami', 'Krishna Janmashtami', (5, 19), '2026-09-04', NF, 's.2.1d', 'All'),
    _e('gaura_parva', 'Gaura Parva', (5, 19), '2026-09-04', COM, 's.2.2b', 'Specific culture or region',
       optional=True, observances=('gaura_parva',), note='Applies to employees who elect it.'),
    _e('gen_z_martyrs_day', "Gen Z Martyrs' Day", (5, 23), '2026-09-08', ND, 's.8c', 'All (Cabinet decision; s.8c had offices open)',
       notice=NOTICE_GEN_Z),
    _e('teej', 'Haritalika Teej', (5, 29), '2026-09-14', WOM, 's.3a', 'Women employees', gender='female', observances=('teej',)),
    _e('constitution_day', 'Constitution Day', (6, 3), '2026-09-19', ND, 's.6.1c', 'All'),
    _e('indra_jatra', 'Indra Jatra', (6, 9), '2026-09-25', REG, 's.5b', 'Kathmandu valley only', districts=KATHMANDU_VALLEY,
       note='Kathmandu valley read as the Kathmandu, Lalitpur and Bhaktapur districts.'),
    _e('jitiya', 'Jitiya', (6, 18), '2026-10-04', WOM, 's.3b', 'Women employees who observe it', gender='female', optional=True,
       observances=('jitiya',), note='Applies to women employees who elect it.'),
    _e('ghatasthapana', 'Ghatasthapana', (6, 25), '2026-10-11', NF, 's.2.1e', 'All'),
    # Dashain, Phulpati to Dwadashi (s.2.1ch): the per-day names are Hajiri's own (07 section 5 row 18).
    _e('dashain_1', 'Dashain (Phulpati)', (6, 31), '2026-10-17', NF, 's.2.1ch', 'All'),
    _e('dashain_2', 'Dashain (Maha Ashtami)', (7, 1), '2026-10-18', NF, 's.2.1ch', 'All'),
    _e('dashain_3', 'Dashain holiday', (7, 2), '2026-10-19', NF, 's.2.1ch', 'All'),
    _e('dashain_4', 'Dashain (Maha Navami)', (7, 3), '2026-10-20', NF, 's.2.1ch', 'All'),
    _e('dashain_5', 'Dashain (Vijaya Dashami)', (7, 4), '2026-10-21', NF, 's.2.1ch', 'All'),
    _e('dashain_6', 'Dashain (Ekadashi)', (7, 5), '2026-10-22', NF, 's.2.1ch', 'All'),
    _e('dashain_7', 'Dashain holiday', (7, 6), '2026-10-23', NF, 's.2.1ch', 'All'),
    # Tihar (s.2.1chh): per-day names are Hajiri's own.
    _e('tihar_1', 'Tihar (Laxmi Puja)', (7, 22), '2026-11-08', NF, 's.2.1chh', 'All'),
    _e('tihar_2', 'Tihar (Gai Puja)', (7, 23), '2026-11-09', NF, 's.2.1chh', 'All'),
    _e('tihar_3', 'Tihar (Govardhan Puja and Mha Puja)', (7, 24), '2026-11-10', NF, 's.2.1chh', 'All'),
    _e('tihar_4', 'Tihar (Bhai Tika)', (7, 25), '2026-11-11', NF, 's.2.1chh', 'All'),
    _e('tihar_5', 'Tihar holiday', (7, 26), '2026-11-12', NF, 's.2.1chh', 'All'),
    _e('falgunanda_jayanti', 'Falgunanda Jayanti', (7, 25), '2026-11-11', REL, 's.7.2a', 'Kirat followers only',
       optional=True, observances=('falgunanda_jayanti',), note='Applies to employees who elect it.'),
    _e('chhath', 'Chhath', (7, 29), '2026-11-15', NF, 's.2.1j', 'All'),
    _e('day_after_chhath', 'Day after Chhath', (7, 30), '2026-11-16', EXTRA, '', 'All (MoHA notice 2083/07/27)',
       notice=NOTICE_KARTIK_30),
    _e('guru_nanak_jayanti', 'Guru Nanak Jayanti', None, None, REL, 's.7.2c', 'Nepali Sikhs only', optional=True,
       observances=('guru_nanak_jayanti',), replaces_names=('Guru Nanak Jayanti',),
       note='"On the day": the date waits for a MoHA notice. Earlier Hajiri lists used 24 Nov 2026 from a commercial '
            'calendar, which is not an official source.'),
    _e('disability_day', 'International Day of Persons with Disabilities', (8, 17), '2026-12-03', DIS, 's.6.2',
       'Employees with disabilities', disability_only=True),
    _e('udhauli', 'Udhauli Parva', (9, 9), '2026-12-24', NF, 's.2.1jh', 'All',
       note='Dhanya Purnima / Udhauli / Yomari / Jyapu Diwas. National holiday; earlier Hajiri lists imported it as optional.'),
    _e('christmas', 'Christmas', (9, 10), '2026-12-25', NF, 's.2.1ñ', 'All'),
    _e('tamu_lhosar', 'Tamu Lhosar', (9, 15), '2026-12-30', NF, 's.2.1t', 'All',
       note='National holiday; earlier Hajiri lists imported it as optional.'),
    _e('dura_mhaipru_nakuma', 'Dura Mhaipru Nakuma', (9, 15), '2026-12-30', COM, 's.2.2c', 'Dura community',
       optional=True, observances=('dura_mhaipru_nakuma',), note='Applies to employees who elect it.'),
    _e('prithvi_jayanti', 'Prithvi Jayanti', (9, 27), '2027-01-11', ND, 's.7.1b', 'All', note='National Unity Day'),
    _e('maghe_sankranti', 'Maghe Sankranti', (10, 1), '2027-01-15', NF, 's.2.1th', 'All'),
    _e('martyrs_day', "Martyrs' Day", (10, 16), '2027-01-30', ND, 's.6.1d', 'All',
       note='Falls on a Saturday in 2083; it matters for rosters whose weekly off is another day.'),
    _e('sonam_lhosar', 'Sonam Lhosar', (10, 24), '2027-02-07', NF, 's.2.1d', 'All',
       note='National holiday; earlier Hajiri lists imported it as optional.'),
    _e('basanta_panchami', 'Basanta Panchami', (10, 28), '2027-02-11', EDU, 's.4', 'Educational institutions only',
       optional=True, observances=('basanta_panchami',), note='For educational institutions; elected only where it applies.'),
    _e('democracy_day', 'Democracy Day', (11, 7), '2027-02-19', ND, 's.6.1e', 'All'),
    _e('maha_shivaratri', 'Maha Shivaratri', (11, 22), '2027-03-06', NF, 's.2.1dh', 'All'),
    _e('womens_day', "International Women's Day", (11, 24), '2027-03-08', WOM, 's.6.1ch', 'All government staff',
       gender='female', observances=('womens_day',),
       note="Women employees, as Labour Act Sec 41(1) gives it; MoHA gives it to all government staff."),
    _e('gyalpo_lhosar', 'Gyalpo Lhosar', (11, 25), '2027-03-09', NF, 's.2.1n', 'All',
       note='National holiday; earlier Hajiri lists imported it as optional.'),
    _e('eid_ul_fitr', 'Eid ul-Fitr', None, None, NF, 's.2.1t', 'All ("on the day")',
       note='"On the day": the date waits for a MoHA notice.'),
    _e('holi_hill', 'Holi (hill districts)', (12, 7), '2027-03-21', REG, 's.2.1d', '56 Himalayan and hill districts',
       optional=True, observances=('holi_hill',),
       note='The notice names the districts. Set them on the holiday (and the branch districts) to apply it by '
            'district; until then it applies to employees who elect it.'),
    _e('holi_terai', 'Holi (Terai districts)', (12, 8), '2027-03-22', REG, 's.2.1d', '21 named Terai districts (Jhapa to Kanchanpur)',
       optional=True, observances=('holi_terai',),
       note='The notice names the districts. Set them on the holiday (and the branch districts) to apply it by '
            'district; until then it applies to employees who elect it.'),
    _e('siruwa_pawani', 'Siruwa Pawani', None, None, COM, 's.2.2d', 'Jhapa, Morang, Sunsari, Siraha, Saptari',
       districts=('Jhapa', 'Morang', 'Sunsari', 'Siraha', 'Saptari'), note='"On the day": the date waits for a MoHA notice.'),
    _e('bhoto_jatra', 'Bhoto Jatra', None, None, REG, 's.5c', 'Kathmandu valley', districts=KATHMANDU_VALLEY,
       note='"On the day": the date waits for a MoHA notice. Kathmandu valley read as the Kathmandu, Lalitpur and '
            'Bhaktapur districts.'),
    _e('ghode_jatra', 'Ghode Jatra', (12, 23), '2027-04-06', REG, 's.5d', 'Kathmandu valley only', districts=KATHMANDU_VALLEY,
       note='Kathmandu valley read as the Kathmandu, Lalitpur and Bhaktapur districts.'),
)

CATALOG: dict[int, tuple[CatalogEntry, ...]] = {2083: HOLIDAYS_2083}


def catalog_years() -> list[int]:
    return sorted(CATALOG)


def catalog_for(bs_year: int) -> tuple[CatalogEntry, ...] | None:
    return CATALOG.get(bs_year)


def dated(entries) -> list[CatalogEntry]:
    return [e for e in entries if not e.tentative]


def awaiting_notice(entries) -> list[CatalogEntry]:
    return [e for e in entries if e.tentative]

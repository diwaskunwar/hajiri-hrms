from django.urls import path

from . import api

P = 'api/v1/jobs'

urlpatterns = [
    path(f'{P}/catalogue', api.CatalogueView.as_view(), name='api_jobs_catalogue'),
    path(f'{P}/families', api.FamiliesView.as_view(), name='api_jobs_families'),
    path(f'{P}/families/<str:id>', api.FamilyView.as_view(), name='api_jobs_family'),
    path(f'{P}/grades', api.GradesView.as_view(), name='api_jobs_grades'),
    path(f'{P}/grades/<str:id>', api.GradeView.as_view(), name='api_jobs_grade'),
    path(f'{P}/designations/<str:id>', api.PlaceView.as_view(), name='api_jobs_designation'),
    path(f'{P}/pay-bands', api.BandsView.as_view(), name='api_jobs_pay_bands'),
    path(f'{P}/descriptions', api.JdsView.as_view(), name='api_jobs_jds'),
    path(f'{P}/descriptions/<str:id>', api.JdView.as_view(), name='api_jobs_jd'),
    path(f'{P}/descriptions/<str:id>/<str:action>', api.JdActionView.as_view(), name='api_jobs_jd_action'),
    path(f'{P}/my-description', api.MyJdView.as_view(), name='api_jobs_my_jd'),
    path(f'{P}/my-description/<str:id>/acknowledge', api.MyJdAckView.as_view(), name='api_jobs_my_jd_ack'),
    path(f'{P}/positions', api.PositionsView.as_view(), name='api_jobs_positions'),
    path(f'{P}/positions/from-staff', api.PositionsFromStaffView.as_view(), name='api_jobs_positions_from_staff'),
    path(f'{P}/positions/rule', api.PositionRuleView.as_view(), name='api_jobs_positions_rule'),
    path(f'{P}/positions/vacant', api.VacantPositionsView.as_view(), name='api_jobs_positions_vacant'),
    path(f'{P}/positions/<str:id>', api.PositionView.as_view(), name='api_jobs_position'),
    path(f'{P}/positions/<str:id>/holder', api.PositionHolderView.as_view(), name='api_jobs_position_holder'),
    path(f'{P}/headcount-plan', api.HeadcountPlanView.as_view(), name='api_jobs_headcount_plan'),
    path(f'{P}/merit-cycles', api.CyclesView.as_view(), name='api_jobs_merit_cycles'),
    path(f'{P}/merit-cycles/<str:id>', api.CycleView.as_view(), name='api_jobs_merit_cycle'),
    path(f'{P}/merit-cycles/<str:id>/proposals/<str:pid>', api.ProposalView.as_view(), name='api_jobs_merit_proposal'),
    path(f'{P}/merit-cycles/<str:id>/<str:action>', api.CycleActionView.as_view(), name='api_jobs_merit_cycle_action'),
]

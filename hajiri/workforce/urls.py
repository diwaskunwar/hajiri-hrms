from django.urls import path

from . import api

P = 'api/v1/workforce'

urlpatterns = [
    path(f'{P}/cost-centres', api.CostCentresView.as_view(), name='api_cost_centres'),
    path(f'{P}/cost-centres/<str:id>', api.CostCentreView.as_view(), name='api_cost_centre'),
    path(f'{P}/employees/<str:id>/placement', api.PlacementView.as_view(), name='api_placement'),
    path(f'{P}/worker-categories', api.CategoriesView.as_view(), name='api_categories'),
    path(f'{P}/worker-categories/starter', api.CategoryStarterView.as_view(), name='api_category_starter'),
    path(f'{P}/worker-categories/<str:id>', api.CategoryView.as_view(), name='api_category'),
    path(f'{P}/contractors', api.ContractorsView.as_view(), name='api_contractors'),
    path(f'{P}/contractors/<str:id>', api.ContractorView.as_view(), name='api_contractor'),
    path(f'{P}/headcount', api.HeadcountView.as_view(), name='api_headcount'),
    path(f'{P}/shift-patterns', api.PatternsView.as_view(), name='api_patterns'),
    path(f'{P}/shift-patterns/<str:id>', api.PatternView.as_view(), name='api_pattern'),
    path(f'{P}/crews', api.CrewsView.as_view(), name='api_crews'),
    path(f'{P}/crews/<str:id>', api.CrewView.as_view(), name='api_crew'),
    path(f'{P}/crews/<str:id>/members', api.CrewMembersView.as_view(), name='api_crew_members'),
    path(f'{P}/crews/<str:id>/members/remove', api.CrewMembersRemoveView.as_view(), name='api_crew_members_remove'),
    path(f'{P}/rotations/apply', api.RotationApplyView.as_view(), name='api_rotation_apply'),
    path(f'{P}/working-time', api.WorkingTimeView.as_view(), name='api_working_time'),
    path(f'{P}/work-week', api.WorkWeekView.as_view(), name='api_work_week'),
    path(f'{P}/work-week/apply', api.WorkWeekApplyView.as_view(), name='api_work_week_apply'),
    path(f'{P}/employees/<str:id>/shop-floor', api.ShopFloorView.as_view(), name='api_shop_floor'),
    path(f'{P}/employees/<str:id>/sign-in-pin', api.SignInPinView.as_view(), name='api_sign_in_pin'),
    path(f'{P}/employees/<str:id>/device-pin', api.DevicePinView.as_view(), name='api_device_pin'),
    path(f'{P}/employees/<str:id>/device-pin/end', api.DevicePinEndView.as_view(), name='api_device_pin_end'),
    path(f'{P}/allowance-rules', api.AllowanceRulesView.as_view(), name='api_allowance_rules'),
    path(f'{P}/allowance-rules/<str:id>', api.AllowanceRuleView.as_view(), name='api_allowance_rule'),
    path(f'{P}/allowance-rules/<str:id>/end', api.AllowanceRuleEndView.as_view(), name='api_allowance_rule_end'),
    path(f'{P}/cost-centre-totals', api.CostCentreTotalsView.as_view(), name='api_cost_centre_totals'),
]

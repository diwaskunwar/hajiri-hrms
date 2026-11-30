from django.urls import path

from . import api

P = 'api/v1/esign'

urlpatterns = [
    path(f'{P}/summary', api.SummaryView.as_view(), name='api_esign_summary'),
    path(f'{P}/mine', api.MineView.as_view(), name='api_esign_mine'),
    path(f'{P}/my-signature', api.MySignatureView.as_view(), name='api_esign_my_signature'),
    path(f'{P}/uploads/<str:file_id>/pages', api.UploadPagesView.as_view(), name='api_esign_upload_pages'),
    path(f'{P}/requests', api.RequestsView.as_view(), name='api_esign_requests'),
    path(f'{P}/bulk', api.BulkView.as_view(), name='api_esign_bulk'),
    path(f'{P}/from-letter', api.FromLetterView.as_view(), name='api_esign_from_letter'),
    path(f'{P}/letter-preview', api.LetterPreviewView.as_view(), name='api_esign_letter_preview'),
    path(f'{P}/batches/<str:batch_id>/remind', api.BatchRemindView.as_view(), name='api_esign_batch_remind'),
    path(f'{P}/batches/<str:batch_id>/send', api.BatchSendView.as_view(), name='api_esign_batch_send'),
    path(f'{P}/batches/<str:batch_id>/void', api.BatchVoidView.as_view(), name='api_esign_batch_void'),
    path(f'{P}/requests/<str:id>', api.RequestView.as_view(), name='api_esign_request'),
    path(f'{P}/requests/<str:id>/send', api.SendView.as_view(), name='api_esign_send'),
    path(f'{P}/requests/<str:id>/send-again', api.SendAgainView.as_view(), name='api_esign_send_again'),
    path(f'{P}/requests/<str:id>/remind', api.RemindView.as_view(), name='api_esign_remind'),
    path(f'{P}/requests/<str:id>/void', api.VoidView.as_view(), name='api_esign_void'),
    path(f'{P}/requests/<str:id>/events', api.EventsView.as_view(), name='api_esign_events'),
    path(f'{P}/requests/<str:id>/original', api.OriginalView.as_view(), name='api_esign_original'),
    path(f'{P}/requests/<str:id>/signed', api.SignedView.as_view(), name='api_esign_signed'),
    path(f'{P}/requests/<str:id>/viewed', api.ViewedView.as_view(), name='api_esign_viewed'),
    path(f'{P}/requests/<str:id>/sign', api.SignView.as_view(), name='api_esign_sign'),
    path(f'{P}/requests/<str:id>/decline', api.DeclineView.as_view(), name='api_esign_decline'),
    path(f'{P}/requests/<str:id>/verify', api.VerifyView.as_view(), name='api_esign_verify'),
    path(f'{P}/requests/<str:id>/attachments', api.AttachmentView.as_view(), name='api_esign_attachment'),
    path(f'{P}/requests/<str:id>/attachments/<str:signer_id>/<int:index>', api.AttachmentFileView.as_view(),
         name='api_esign_attachment_file'),
    path(f'{P}/saved-fields', api.SavedFieldsView.as_view(), name='api_esign_saved_fields'),
]

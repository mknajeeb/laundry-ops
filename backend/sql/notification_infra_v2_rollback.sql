-- Non-destructive rollback for notification infrastructure v2.
-- Do not drop notification_outbox, notification_inbox, or notification_deliveries.
-- Do not drop push_device_registrations.device_class.
-- Pending events, inbox history, and provider ids stay in place.
--
-- Turn the switches off instead:
--   NOTIFICATION_OUTBOX_DISPATCH=0
--   NOTIFICATION_OUTBOX_WORKER=0
--
-- With dispatch off, stored events are not sent. With the worker off, the
-- standalone process exits before it reads the queue. The previous immediate
-- path is used only when the outbox table is absent.

SELECT 'notification rollback is a configuration switch' AS rollback_mode;

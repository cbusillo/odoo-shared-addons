-- noinspection SqlWithoutWhere
DELETE FROM discuss_channel_rtc_session;
UPDATE discuss_channel SET sfu_channel_uuid = NULL, sfu_server_url = NULL
WHERE sfu_channel_uuid IS NOT NULL OR sfu_server_url IS NOT NULL;

DO $$
BEGIN
    IF to_regclass('auth_passkey_key') IS NOT NULL THEN
        -- noinspection SqlWithoutWhere
        DELETE FROM auth_passkey_key;
    END IF;
    IF to_regclass('auth_totp_wizard') IS NOT NULL THEN
        -- noinspection SqlWithoutWhere
        DELETE FROM auth_totp_wizard;
    END IF;
    IF to_regclass('auditlog_http_session') IS NOT NULL THEN
        -- noinspection SqlWithoutWhere
        DELETE FROM auditlog_http_session;
    END IF;
    IF to_regclass('calendar_event') IS NOT NULL THEN
        UPDATE calendar_event
        SET videocall_location = CASE
                WHEN substring(videocall_location FROM '/calendar/join_videocall/([^/]+)$') = access_token THEN NULL
                ELSE videocall_location
            END,
            access_token = NULL
        WHERE access_token IS NOT NULL;
        UPDATE calendar_attendee SET access_token = NULL WHERE access_token IS NOT NULL;
    END IF;
END;
$$;

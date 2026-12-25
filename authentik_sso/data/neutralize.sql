UPDATE res_users SET authentik_session_key = NULL WHERE authentik_session_key IS NOT NULL;

//! sessions.rs 的单测 (从主文件拆出来, 主文件守 800 行线)。

use super::*;

mod list_order_tests {
    use super::*;

    /// 12/13: 微信是同一个会话一直续着用 —— 几天前开的会话今天又说了话, 要排到最前、按今天算。
    #[test]
    fn list_orders_by_last_message_not_start() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, model TEXT,
                 started_at REAL, ended_at REAL, end_reason TEXT, message_count INTEGER,
                 input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                 cache_write_tokens INTEGER, reasoning_tokens INTEGER, deleted_at INTEGER);
             CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                 content TEXT, timestamp REAL);
             INSERT INTO sessions (id, source, title, model, started_at, message_count) VALUES
                 ('wx', 'weixin', '微信老会话', 'm', 1000.0, 4),
                 ('new', 'weixin', '新会话', 'm', 2000.0, 2),
                 ('empty', 'weixin', '没消息', 'm', 1500.0, 0);
             INSERT INTO messages (session_id, role, content, timestamp) VALUES
                 ('wx', 'user', '早', 1001.0), ('wx', 'user', '今天又问一句', 3000.0),
                 ('new', 'user', '你好', 2001.0);",
        )
        .unwrap();
        let list = list_on(&conn).unwrap();
        let ids: Vec<&str> = list.iter().map(|m| m.id.as_str()).collect();
        assert_eq!(ids, ["wx", "new", "empty"]);
        assert_eq!(list[0].last_active_at, unix_to_iso(3000.0));
        assert_eq!(list[0].started_at, unix_to_iso(1000.0));
        // 没消息的按开始时间
        assert_eq!(list[2].last_active_at, unix_to_iso(1500.0));
        assert_eq!(meta_by_id(&conn, "wx").unwrap().last_active_at, unix_to_iso(3000.0));
    }

    /// 12/13: 微信会话删了 hermes 还往里记 —— 删除之后来了新消息就恢复显示; 删后没动静的、不是微信的照旧隐藏。
    #[test]
    fn deleted_weixin_session_comes_back_when_new_message_arrives() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, model TEXT,
                 started_at REAL, ended_at REAL, end_reason TEXT, message_count INTEGER,
                 input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                 cache_write_tokens INTEGER, reasoning_tokens INTEGER, deleted_at INTEGER);
             CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                 content TEXT, timestamp REAL);
             CREATE TABLE catfish_companion_sessions (session_id TEXT PRIMARY KEY, origin TEXT NOT NULL, created_at REAL NOT NULL);
             INSERT INTO catfish_companion_sessions VALUES ('app', 'companion', 1000.0);
             INSERT INTO sessions (id, source, title, model, started_at, message_count, deleted_at) VALUES
                 ('wx_back', 'weixin', '删后又发', 'm', 1000.0, 2, 1500),
                 ('wx_quiet', 'weixin', '删后没动静', 'm', 1000.0, 1, 1500),
                 ('app', 'api_server', 'Companion 删了的', 'm', 1000.0, 2, 1500);
             INSERT INTO messages (session_id, role, content, timestamp) VALUES
                 ('wx_back', 'user', '删之前', 1001.0), ('wx_back', 'user', '删之后', 2000.0),
                 ('wx_quiet', 'user', '删之前', 1001.0),
                 ('app', 'assistant', '删之后才写完', 2000.0);",
        )
        .unwrap();
        let ids: Vec<String> = list_on(&conn).unwrap().into_iter().map(|m| m.id).collect();
        assert_eq!(ids, ["wx_back"]);
        let cleared: Option<i64> = conn
            .query_row("SELECT deleted_at FROM sessions WHERE id = 'wx_back'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(cleared, None, "清掉删除标记, 员工可以再删一次");
    }

    /// 12/31: 沙漏只在 hermes 说「这一轮在跑」时显示 —— 刚答完的、被杀掉没清的、已结束的都不显。
    #[test]
    fn running_follows_hermes_turn_clock() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, model TEXT,
                 started_at REAL, ended_at REAL, end_reason TEXT, message_count INTEGER,
                 input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                 cache_write_tokens INTEGER, reasoning_tokens INTEGER, deleted_at INTEGER,
                 turn_started_at REAL, last_activity_at REAL);
             CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                 content TEXT, timestamp REAL);",
        )
        .unwrap();
        let now = chrono::Utc::now().timestamp() as f64;
        for (id, ended, turn, active) in [
            ("just_answered", None, None, Some(now - 10.0)),
            ("long_running", None, Some(now - 1200.0), Some(now - 50.0)),
            ("just_started", None, Some(now - 1.0), None),
            ("killed", None, Some(now - 1200.0), Some(now - 900.0)),
            ("ended", Some(now), Some(now - 5.0), Some(now - 5.0)),
        ] {
            conn.execute(
                "INSERT INTO sessions (id, source, model, started_at, message_count, ended_at, turn_started_at, last_activity_at)
                 VALUES (?1, 'weixin', 'm', 1000.0, 1, ?2, ?3, ?4)",
                params![id, ended, turn, active],
            )
            .unwrap();
            conn.execute(
                "INSERT INTO messages (session_id, role, content, timestamp) VALUES (?1, 'user', '问', ?2)",
                params![id, now - 10.0],
            )
            .unwrap();
        }
        let mut running: Vec<String> =
            list_on(&conn).unwrap().into_iter().filter(|m| m.is_possibly_streaming).map(|m| m.id).collect();
        running.sort();
        assert_eq!(running, ["just_started", "long_running"]);
        assert!(meta_by_id(&conn, "long_running").unwrap().is_possibly_streaming);
        assert!(!meta_by_id(&conn, "just_answered").unwrap().is_possibly_streaming);
    }
}

mod hermes_content_tests {
    use super::*;

    #[test]
    fn multimodal_sentinel_decodes_to_text_and_screenshot_markers() {
        // 10/16 林舟那条的形状: 文字 → 4 张图 → 召回的记忆 (作为尾部 text part)
        let parts = serde_json::json!([
            {"type": "text", "text": "依据视频的内容写一个学习简报"},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/4AAQ"}},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/4AAQ"}},
            {"type": "text", "text": "<memory-context>\n[System note: recalled]\n</memory-context>"}
        ]);
        let raw = format!("{HERMES_JSON_SENTINEL}{parts}");
        assert_eq!(
            decode_hermes_content(raw),
            "依据视频的内容写一个学习简报\n[screenshot]\n[screenshot]\n<memory-context>\n[System note: recalled]\n</memory-context>"
        );
    }

    #[test]
    fn plain_text_and_unparseable_bodies_pass_through() {
        assert_eq!(decode_hermes_content("普通文字".into()), "普通文字");
        // 坏 JSON: 去哨兵原样给, 不带 NUL
        assert_eq!(decode_hermes_content(format!("{HERMES_JSON_SENTINEL}[{{broken")), "[{broken");
        // JSON 字符串形态也认
        assert_eq!(decode_hermes_content(format!("{HERMES_JSON_SENTINEL}\"只有字\"")), "只有字");
        // 没有 text 的纯图消息 → 只剩占位
        assert_eq!(
            decode_hermes_content(format!("{HERMES_JSON_SENTINEL}[{{\"type\":\"image_url\",\"image_url\":{{\"url\":\"x\"}}}}]")),
            "[screenshot]"
        );
    }

    #[test]
    fn decode_runs_before_truncate_so_base64_never_eats_the_budget() {
        let big = "A".repeat(MAX_MESSAGE_CHARS * 3);
        let raw = format!(
            "{HERMES_JSON_SENTINEL}[{{\"type\":\"text\",\"text\":\"问题\"}},{{\"type\":\"image_url\",\"image_url\":{{\"url\":\"data:image/png;base64,{big}\"}}}}]"
        );
        let shown = truncate(decode_hermes_content(raw));
        assert_eq!(shown, "问题\n[screenshot]");
        assert!(!shown.contains("已截断"));
    }
}

mod display_kind_tests {
    use super::*;

    fn db(with_marks: bool) -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        let extra = if with_marks { ", display_kind TEXT, _compressed_summary INTEGER NOT NULL DEFAULT 0" } else { "" };
        conn.execute_batch(&format!(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, \
             tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL{extra});"
        )).unwrap();
        conn
    }

    #[test]
    fn hermes_marks_become_display_kind_for_both_roles() {
        let conn = db(true);
        conn.execute_batch(
            "INSERT INTO messages (session_id, role, content, timestamp, _compressed_summary, display_kind) VALUES \
             ('s', 'user', '[CONTEXT COMPACTION — REFERENCE ONLY] …', 1.0, 1, NULL), \
             ('s', 'assistant', '[PRIOR CONTEXT — for reference only] …', 2.0, 1, NULL), \
             ('s', 'assistant', '', 3.0, 0, 'hidden'), \
             ('s', 'user', '[System note: gateway restarted]', 4.0, 0, 'internal_notification'), \
             ('s', 'assistant', '正常回答', 5.0, 0, '  ');",
        ).unwrap();
        let kinds: Vec<Option<String>> = messages_blocking(&conn, "s").unwrap().into_iter().map(|m| m.display_kind).collect();
        assert_eq!(kinds, vec![
            Some("compaction".into()), Some("compaction".into()), Some("hidden".into()),
            Some("internal_notification".into()), None,
        ]);
    }

    #[test]
    fn failed_turn_carries_its_reason() {
        let conn = db(true);
        conn.execute_batch(
            "ALTER TABLE messages ADD COLUMN display_metadata TEXT; \
             INSERT INTO messages (session_id, role, content, timestamp, display_kind, display_metadata) VALUES \
             ('s', 'assistant', 'This turn did not complete.', 1.0, 'failed_turn', '{\"error\": \"调用频率超限 (429)\"}'), \
             ('s', 'assistant', '好', 2.0, NULL, '坏的 json');",
        ).unwrap();
        let got: Vec<Option<String>> = messages_blocking(&conn, "s").unwrap().into_iter().map(|m| m.display_error).collect();
        assert_eq!(got, vec![Some("调用频率超限 (429)".into()), None]);
    }

    fn insert(conn: &Connection, sql: &str) { conn.execute_batch(sql).unwrap(); }

    fn full_db() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, \
             tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL, display_kind TEXT, \
             _compressed_summary INTEGER NOT NULL DEFAULT 0, message_uid TEXT, \
             active INTEGER NOT NULL DEFAULT 1, compacted INTEGER NOT NULL DEFAULT 0);",
        ).unwrap();
        conn
    }

    #[test]
    fn compaction_clones_show_once_and_keep_their_place() {
        // 10/16 截图那条的形状: 原行 (0,0) → 克隆 (0,1) → 再克隆 (1,0), 同 uid 同时间戳
        let conn = full_db();
        insert(&conn, "INSERT INTO messages (session_id, role, content, timestamp, message_uid, active, compacted) VALUES \
            ('s', 'assistant', '今天是 10/15 — 待办到期', 10.0, 'a1', 1, 0), \
            ('s', 'user', '银行卡转钱已经完成', 11.0, 'u1', 0, 0), \
            ('s', 'assistant', '已勾掉。', 12.0, 'a2', 0, 0), \
            ('s', 'user', '[CONTEXT COMPACTION — REFERENCE ONLY] …', 12.5, 'sum', 1, 0), \
            ('s', 'user', '银行卡转钱已经完成', 11.0, 'u1', 0, 1), \
            ('s', 'assistant', '已勾掉。', 12.0, 'a2', 0, 0), \
            ('s', 'assistant', '已勾掉。', 12.0, 'a2', 1, 0), \
            ('s', 'user', '下一个问题', 13.0, 'u2', 1, 0);");
        let shown: Vec<String> = messages_blocking(&conn, "s").unwrap().into_iter().map(|m| m.content).collect();
        assert_eq!(shown, vec![
            "今天是 10/15 — 待办到期", "银行卡转钱已经完成", "已勾掉。",
            "[CONTEXT COMPACTION — REFERENCE ONLY] …", "下一个问题",
        ]);
    }

    #[test]
    fn retracted_turns_hide_but_summarized_history_stays() {
        let conn = full_db();
        insert(&conn, "INSERT INTO messages (session_id, role, content, timestamp, message_uid, active, compacted) VALUES \
            ('s', 'user', '老问题 (已被摘要掉)', 1.0, 'old', 0, 1), \
            ('s', 'user', '打错了, 重来', 2.0, 'retracted', 0, 0), \
            ('s', 'user', '正确的问题', 3.0, 'ok', 1, 0);");
        let shown: Vec<String> = messages_blocking(&conn, "s").unwrap().into_iter().map(|m| m.content).collect();
        assert_eq!(shown, vec!["老问题 (已被摘要掉)", "正确的问题"]);
    }

    #[test]
    fn companion_written_rows_without_uid_dedupe_by_shape() {
        // Companion 自己 append 的行没有 uid, hermes 克隆它们时 uid 列照抄 (还是空) → 角色+时间戳+正文 认
        let conn = full_db();
        insert(&conn, "INSERT INTO messages (session_id, role, content, timestamp, message_uid, active, compacted) VALUES \
            ('s', 'user', '你好', 5.0, NULL, 0, 0), \
            ('s', 'user', '你好', 5.0, NULL, 1, 0), \
            ('s', 'user', '你好', 6.0, NULL, 1, 0);");   // 另一次真的又说了「你好」: 时间戳不同, 不是重复
        let shown: Vec<(i64, String)> = messages_blocking(&conn, "s").unwrap().into_iter().map(|m| (m.id, m.content)).collect();
        assert_eq!(shown, vec![(1, "你好".into()), (3, "你好".into())]);  // 留原件 (id 1), 附件索引指的是它
    }

    #[test]
    fn old_db_without_mark_columns_still_loads() {
        let conn = db(false);
        conn.execute_batch("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s', 'user', '你好', 1.0);").unwrap();
        let rows = messages_blocking(&conn, "s").unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].display_kind, None);
        assert_eq!(rows[0].content, "你好");
    }
}

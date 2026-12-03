# Application catalogue reference

Generated originally by `03.TOOLS/tools/generate_catalogue_docs.py`, which no longer exists; the owner table and the Approve on phone row were corrected by hand on 2026-12-03 against origin/main. The node and host tables below were not regenerated.

This describes this source tree. It makes no installed or release claim.

## Shared runtime owners

The NOGRAPH server (D-014) answers every Studio route from the owner that holds that data in one plain file or one small SQLite file. The universal graph journal is never opened.

| Job | Owner |
|---|---|
| Studio HTTP routes | [NoGraphServer](../11.ARCHHUB-APP/01.APP/nodelang/nograph_server.py#L181) |
| Canvas documents, workflows, skills (`*.archhub`) | [SessionFiles](../11.ARCHHUB-APP/01.APP/nodelang/session_files.py#L2188) |
| Workshop messages (`workshop/messages.sqlite3`) | [workshop_mailbox](../11.ARCHHUB-APP/01.APP/nodelang/workshop_mailbox.py#L80) |
| Settings (`settings/<owner>.json`) | [declared_settings](../11.ARCHHUB-APP/01.APP/nodelang/settings_owner.py#L1504) |
| Approvals: run mode, per-tool rules, phone cards | [decide](../11.ARCHHUB-APP/01.APP/nodelang/hook_decision.py#L2985) |
| Account sync (account is the source, this PC caches) | [put](../11.ARCHHUB-APP/01.APP/nodelang/account_sync.py#L124) |
| Brain follows the account | [sync_with_account](../11.ARCHHUB-APP/01.APP/nodelang/brain_files.py#L419) |
| Host connectors | [probe_connectors](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L648) |
| Node Library | [library_catalogue](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L2986) |

## Application Settings parameters

Settings, card parameters and recovery read these same values. Backup count defaults to 3. The byte budget covers recovery copies; a new copy larger than its budget is refused. Armed update recovery is protected. Migration snapshots preserve their original sources and reuse an exact failed-attempt backup on retry. No legacy source data is deleted.

| Parameter | Default | Bounds |
|---|---|---|
| stale_claim_after_idle_minutes | 30 | {"max": 1440, "min": 1, "step": 1} |
| archive_after_idle_days | 20 | {"max": 3650, "min": 1, "step": 1} |
| tick_cadence_minutes | 5 | {"max": 1440, "min": 1, "step": 1} |
| backup_count | 3 | {"max": 100, "min": 1, "step": 1} |
| backup_budget_bytes | 10737418240 | {"max": 1099511627776, "min": 1048576, "step": 1048576} |
| keep_running_in_tray | 0 | {"max": 1, "min": 0, "step": 1} |
| update_check_interval_minutes | 30 | {"max": 1440, "min": 1, "step": 1} |
| update_idle_minutes | 15 | {"max": 1440, "min": 1, "step": 1} |
| update_auto_apply_on_quit | 1 | {"max": 1, "min": 0, "step": 1} |
| update_preview_channel | 0 | {"max": 1, "min": 0, "step": 1} |

## Node catalogue

Approve on phone (`thing:phone`): input `request`; outputs `decision` (allow or deny) and `answered`. Its parameters are the Settings > Connections > Phone and cloud rows; changing one changes the other.

| Group | Node | Engine | Defaults | Implementation | Visibility |
|---|---|---|---|---|---|
| trigger | tr_manual | trigger.emit | {} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | tr_schedule | trigger.schedule | {"daily_at": "08:00", "every_seconds": "300", "schedule": "every day 08:00"} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | tr_file | trigger.file | {"debounce_seconds": "5", "folder": "", "pattern": "*.*"} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | tr_host | trigger.host | {"event": "revit.document_saved"} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | tr_approval | trigger.approval | {"grant_id": "revit-write"} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | tr_webhook | trigger.webhook | {"token": "", "url": ""} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| trigger | thing:phone | thing.phone | {"armed": false, "only_when_away": true, "away_after_minutes": 5, "answer_window": 120, "then": "Ask on the PC"} | [_run_phone](../11.ARCHHUB-APP/01.APP/nodelang/canvas_documents.py#L318) | visible |
| input | n_number | data.constant | {"max": "", "min": "", "value": "0"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_text | data.constant | {"value": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_list | data.list | {"value": "[1, 2, 3]"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_yesno | data.constant | {"value": "false"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_file | data.constant | {"extensions": "", "value": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_colour | data.constant | {"value": "#d97757"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_parameter | input.parameter | {"default": "", "name": "parameter", "type": "any"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| input | n_slider | input.slider | {"max": "100", "min": "0", "step": "1", "value": "50"} | [slider](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L587) | visible |
| input | n_run | trigger.emit | {} | [trigger_emit](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L72) | visible |
| host | h_read | host.read | {"host": "Revit", "operation": "List walls", "view": "active"} | [host_read](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1291) | visible |
| host | r_xl_range | office.read | {"file": "", "operation": "excel.read_range", "range": "A1:B10", "sheet": "Sheet1"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | visible |
| host | b_all_category | revit.elements_of_category | {"category": "Walls", "scope": "document"} | [revit_elements_of_category](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L197) | visible |
| host | b_get_parameter | revit.get_parameter | {} | [revit_get_parameter](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L210) | visible |
| host | b_set_parameter | revit.set_parameter_by_name | {} | [revit_set_parameter](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L227) | visible |
| host | b_create_sheets | revit.create_sheets | {} | [revit_create_sheets](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L254) | visible |
| host | b_renumber | revit.renumber_rename | {} | [revit_renumber_rename](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L268) | visible |
| host | h_revit | revit.sessions | {} | [revit_sessions](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L160) | hidden |
| host | h_autocad | cad.host_lines | {} | [cad_lines_from_host](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L305) | hidden |
| host | h_max | max.exec | {"code": ""} | [max_exec](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L395) | hidden |
| host | h_rhino | rhino.exec | {"code": ""} | [rhino_exec](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L435) | hidden |
| host | h_blender | blender.exec | {"code": ""} | [blender_exec](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L448) | hidden |
| host | h_excel | office.read | {"operation": "excel.list_workbooks"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |
| host | h_word | office.read | {"operation": "word.list_documents"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |
| host | h_ppt | office.read | {"operation": "powerpoint.list_presentations"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |
| host | h_outlook | outlook.inbox | {"count": "20"} | [outlook_inbox](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L485) | hidden |
| host | h_notion | notion.search | {"query": ""} | [notion_search](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L537) | hidden |
| host | h_dropbox | dropbox.list | {"path": ""} | [dropbox_list](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L562) | hidden |
| host | h_speckle | library.push_speckle | {"branch": "archhub/main", "message": "ArchHub push", "project": "", "server": ""} | [push_speckle](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1246) | hidden |
| shape | s_filter | shape.filter | {"mode": "keep", "predicate": "item.height > 3000"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_map | shape.map | {"expression": "item"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_sort | shape.sort | {"by": "name", "direction": "asc"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_group | shape.group | {"by": "category"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_unique | shape.unique | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_pluck | shape.pluck | {"field": "name"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_count | shape.count | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_slice | shape.slice | {"count": "10", "from": "start"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_flatten | shape.flatten | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| shape | s_join | shape.concat | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| transform | t_set_field | library.set_field | {"field": "", "value": ""} | [set_field](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L219) | visible |
| transform | t_move_handoff | library.move | {"dx": "0", "dy": "0", "dz": "0"} | [move](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L308) | visible |
| transform | t_rotate_handoff | library.rotate | {"cx": "0", "cy": "0", "degrees": "0"} | [rotate](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L323) | visible |
| transform | t_scale_handoff | library.scale | {"cx": "0", "cy": "0", "factor": "1"} | [scale](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L346) | visible |
| transform | t_setp | library.set_field | {"field": "", "value": ""} | [set_field](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L219) | hidden |
| transform | t_move | library.move | {"dx": "0", "dy": "0", "dz": "0"} | [move](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L308) | hidden |
| transform | t_rot | library.rotate | {"cx": "0", "cy": "0", "degrees": "0"} | [rotate](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L323) | hidden |
| transform | t_scale | library.scale | {"cx": "0", "cy": "0", "factor": "1"} | [scale](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L346) | hidden |
| transform | t_group | shape.group | {"by": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| transform | t_sort | shape.sort | {"by": "", "direction": "asc"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| logic | l_if_handoff | control.if | {"condition": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| logic | l_foreach | control.foreach | {"items": ""} | [control_foreach](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L78) | visible |
| logic | l_switch_handoff | control.switch | {"cases": "a, b, c", "key": "a"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| logic | l_loop_handoff | control.foreach | {} | [control_foreach](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L78) | visible |
| logic | l_merge_handoff | control.merge | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| logic | l_if | control.if | {"condition": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| logic | l_switch | control.switch | {"cases": "a, b, c", "key": "a"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| logic | l_loop | control.foreach | {} | [control_foreach](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L78) | hidden |
| logic | l_merge | control.merge | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| document | d_add_text | library.add_text | {"text": "", "x": "0", "y": "0"} | [add_text](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L460) | visible |
| document | d_dimensions | library.dimensions | {"offset": "0", "style": "aligned"} | [dimensions](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L477) | visible |
| document | d_tag_rooms | library.tag_rooms | {} | [tag_rooms](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1052) | visible |
| document | d_place_tags | library.place_tags | {"category": "Doors", "leader": "true"} | [place_tags](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1086) | visible |
| document | d_place_sheet | library.place_on_sheet | {"sheet": "", "views": ""} | [place_on_sheet](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1129) | visible |
| document | d_schedule | library.build_schedule | {"columns": ""} | [build_schedule](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L525) | visible |
| document | d_legend | library.make_legend | {"by": "type"} | [make_legend](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L543) | visible |
| file | f_write_table | excel.write_range | {"format": "xlsx", "range": "A1", "sheet": "Sheet1"} | [excel_write_range](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L476) | visible |
| text | text_ops | text.ops | {"fill": " ", "operation": "replace", "pattern": "", "replacement": "", "separator": ",", "template": "{value}", "text": "", "width": "0"} | [text_ops](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L517) | visible |
| math | math_expression | math.expression | {"a": "0", "b": "0", "expression": "a + b"} | [expression](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L561) | visible |
| math | math_series | math.series | {"count": "10", "start": "0", "step": "1"} | [series](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L577) | visible |
| ai | ai_master | ai.master | {"action": "think", "model": "", "prompt": ""} | [ai_master](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1450) | visible |
| ai | ai_recall | brain.recall | {"limit": "5", "query": ""} | [brain_recall](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L207) | visible |
| ai | i_think | library.think | {"max_tokens": "600", "model": "", "prompt": ""} | [think](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L744) | hidden |
| ai | i_match | library.match_skill | {"count": "3", "intent": ""} | [match_skill](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L772) | hidden |
| ai | i_embed | library.embed | {"query": ""} | [embed](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L796) | hidden |
| ai | i_vis | library.vision | {"image_path": "", "max_tokens": "600", "model": "", "prompt": ""} | [vision](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L921) | hidden |
| governance | g_remember | brain.remember | {"source": "nodeslib", "text": ""} | [remember](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L619) | visible |
| governance | g_dryrun_diff | archhub.dry_run_diff | {"changes": "[]"} | [dry_run_diff](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L638) | visible |
| governance | g_host_health | host.health | {"host": ""} | [host_health](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L645) | visible |
| governance | g_evidence_attach | evidence.attach | {"path": ""} | [evidence_attach](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L652) | visible |
| governance | g_approval_gate | approval.gate | {"operation": "revit.write", "scope": "revit.write"} | [approval_gate](../11.ARCHHUB-APP/01.APP/nodelang/nodeslib_v2_engines.py#L598) | visible |
| governance | g_rule_check | library.rule_check | {"operator": ">", "parameter": "height", "value": "3000"} | [rule_check](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L191) | visible |
| watch | w_watch | watch.preview | {"as": "table"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| output | o_result | output.parameter | {"name": "result"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| output | o_skill_handoff | library.save_skill | {"description": "", "name": "", "path": ""} | [save_skill](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L581) | visible |
| output | o_pdf_handoff | library.publish_pdf | {"folder": "", "sheets": ""} | [publish_pdf](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L986) | visible |
| output | o_email_handoff | library.draft_email | {"subject": "", "to": ""} | [draft_email](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L852) | visible |
| output | o_notify_handoff | library.notify | {"message": "", "notice_title": "ArchHub"} | [notify](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L824) | visible |
| output | o_speckle_send | speckle.send | {"branch": "main", "project": ""} | [push_speckle](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1246) | visible |
| output | o_skill | library.save_skill | {"description": "", "name": "", "path": ""} | [save_skill](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L581) | hidden |
| output | o_email | library.draft_email | {"body": "", "subject": "", "to": ""} | [draft_email](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L852) | hidden |
| output | o_notify | library.notify | {"message": "", "notice_title": "ArchHub"} | [notify](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L824) | hidden |
| output | o_pdf | library.publish_pdf | {"folder": "", "sheets": ""} | [publish_pdf](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L986) | hidden |
| output | o_spk | library.push_speckle | {"branch": "archhub/main", "message": "ArchHub push", "project": "", "server": ""} | [push_speckle](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1246) | hidden |
| output | o_term | library.terminal | {"command": "", "cwd": ""} | [terminal_unbound](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1365) | hidden |
| note | n_note | note | {"text": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| note | n_reroute | reroute | {} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | visible |
| skill | sk_skill | skill.wrap | {"name": "untitled skill"} | [skill_wrap](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1470) | visible |
| enforce | archhub_enforce | archhub.enforce | {"author": "", "compiler_jobs": 2, "compiler_rustflags": "-C target-feature=+crt-static", "compiler_timeout": 240, "daily_alert_budget": 5, "intent": "", "intent_rule_set": "03.TOOLS/tools/archhub-compiler/rules.json", "max_attempts": 3, "post_limit": 3000, "repo_root": "", "rule_set": "product-v1", "rules": "{\"document\":{\"block_types\":[\"paragraph\",\"heading\"]},\"model\":{\"value_types\":[\"string\",\"number\",\"integer\",\"boolean\",\"object\",\"list\"]},\"post\":{\"platforms\":[\"web\"]}}", "why": ""} | [engine](../11.ARCHHUB-APP/01.APP/nodelang/enforce.py#L172) | visible |
| filter | f_type | shape.filter | {"mode": "keep", "predicate": "item.type == ''"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| filter | f_cat | shape.filter | {"mode": "keep", "predicate": "item.category == ''"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| filter | f_level | shape.filter | {"mode": "keep", "predicate": "item.level == ''"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| filter | f_param | shape.filter | {"mode": "keep", "predicate": "item.parameter == ''"} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| filter | f_pred | shape.filter | {"mode": "keep", "predicate": ""} | [run_stem_operation](../11.ARCHHUB-APP/01.APP/nodelang/stem_graph_evaluation.py#L849) | hidden |
| annotate | a_text | library.add_text | {"text": "", "x": "0", "y": "0"} | [add_text](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L460) | hidden |
| annotate | a_dims | library.dimensions | {"offset": "0", "style": "aligned"} | [dimensions](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L477) | hidden |
| annotate | a_rooms | library.tag_rooms | {} | [tag_rooms](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1052) | hidden |
| annotate | a_tags | library.place_tags | {"category": "Doors", "leader": "true"} | [place_tags](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1086) | hidden |
| compose | c_sched | library.build_schedule | {"columns": ""} | [build_schedule](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L525) | hidden |
| compose | c_legend | library.make_legend | {"by": "type"} | [make_legend](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L543) | hidden |
| compose | c_sheet | library.place_on_sheet | {"sheet": "", "views": ""} | [place_on_sheet](../11.ARCHHUB-APP/01.APP/nodelang/library_engines.py#L1129) | hidden |
| tools | tool_studio | tool.studio | {"tool": "studio"} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| tools | tool_workshop | tool.workshop | {"archive_after_idle_days": "20", "backup_budget_bytes": 10737418240, "backup_count": 3, "keep_running_in_tray": false, "stale_claim_after_idle_minutes": "30", "tick_cadence_minutes": 5, "tool": "workshop", "update_auto_apply_on_quit": true, "update_check_interval_minutes": 30, "update_idle_minutes": 15, "update_preview_channel": false} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| tools | tool_brain | tool.brain | {"tool": "brain"} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| tools | tool_baboom | tool.baboom | {"start_with_archhub": true, "tool": "baboom"} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| tools | tool_connectors | tool.connectors | {"tool": "connectors"} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| tools | tool_cloud | tool.cloud | {"tool": "cloud"} | [tool_settings](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L38) | hidden |
| workshop | w_workshop | workshop.conversation | {"conversation": ""} | [approval_required](../11.ARCHHUB-APP/01.APP/nodelang/workshop_workflow.py#L73) | hidden |
| workshop | w_agent | agent.session | {"agent": "", "message": ""} | [approval_required](../11.ARCHHUB-APP/01.APP/nodelang/workshop_workflow.py#L73) | hidden |
| workshop | w_review | workshop.review | {"reviewer": ""} | [approval_required](../11.ARCHHUB-APP/01.APP/nodelang/workshop_workflow.py#L73) | hidden |
| read | r_walls | revit.read | {"operation": "revit.list_walls"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_doors | revit.read | {"operation": "revit.list_doors"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_windows | revit.read | {"operation": "revit.list_windows"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_sheets | revit.read | {"operation": "revit.list_sheets"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_views | revit.read | {"operation": "revit.list_views"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_levels | revit.read | {"operation": "revit.list_levels"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_selection | revit.read | {"operation": "revit.get_selection"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_warnings | revit.read | {"operation": "revit.list_warnings"} | [revit_read](../11.ARCHHUB-APP/01.APP/nodelang/pipeline_engines.py#L279) | hidden |
| read | r_xl_sheets | office.read | {"operation": "excel.list_worksheets"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |
| read | r_doc_paras | office.read | {"operation": "word.list_paragraphs"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |
| read | r_ppt_slides | office.read | {"operation": "powerpoint.list_slides"} | [office_read](../11.ARCHHUB-APP/01.APP/nodelang/host_brokers.py#L461) | hidden |

## Host operation catalogue

Operations and defaults below come directly from the source used to seed the graph. The Revit operations execute through [the Revit adapter](../11.ARCHHUB-APP/01.APP/nodelang/clean_revit_adapter.py).

| Host | Operation | Kind | Inputs and defaults |
|---|---|---|---|
| revit | revit.list_doors | read | {"instance": ""} |
| revit | revit.list_windows | read | {"instance": ""} |
| revit | revit.list_walls | read | {"instance": ""} |
| revit | revit.list_rooms | read | {"instance": ""} |
| revit | revit.list_levels | read | {"instance": ""} |
| revit | revit.list_views | read | {"instance": ""} |
| revit | revit.list_sheets | read | {"instance": ""} |
| revit | revit.list_families | read | {"instance": ""} |
| revit | revit.list_warnings | read | {"instance": ""} |
| revit | revit.get_selection | read | {"instance": ""} |
| revit | revit.list_schedules | read | {"instance": ""} |
| revit | revit.list_revisions | read | {"instance": ""} |
| revit | revit.list_grids | read | {"instance": ""} |
| revit | revit.list_worksets | read | {"instance": ""} |
| revit | revit.list_links | read | {"instance": ""} |
| revit | revit.list_cad_imports | read | {"instance": ""} |
| revit | revit.list_view_templates | read | {"instance": ""} |
| revit | revit.list_phases | read | {"instance": ""} |
| revit | revit.list_design_options | read | {"instance": ""} |
| revit | revit.list_groups | read | {"instance": ""} |
| revit | revit.list_in_place_families | read | {"instance": ""} |
| revit | revit.list_titleblocks | read | {"instance": ""} |
| revit | revit.list_materials | read | {"instance": ""} |
| revit | revit.list_project_parameters | read | {"instance": ""} |
| revit | revit.list_views_not_on_sheet | read | {"instance": ""} |
| revit | revit.list_rooms_unplaced | read | {"instance": ""} |
| revit | revit.count_by_category | read | {"instance": ""} |
| revit | revit.list_text_notes | read | {"instance": ""} |
| revit | revit.list_floors | read | {"instance": ""} |
| revit | revit.list_ceilings | read | {"instance": ""} |
| revit | revit.list_roofs | read | {"instance": ""} |
| revit | revit.list_columns | read | {"instance": ""} |
| revit | revit.list_stairs | read | {"instance": ""} |
| revit | revit.list_railings | read | {"instance": ""} |
| revit | revit.list_curtain_walls | read | {"instance": ""} |
| revit | revit.list_wall_types | read | {"instance": ""} |
| revit | revit.list_areas | read | {"instance": ""} |
| revit | revit.list_line_styles | read | {"instance": ""} |
| revit | revit.list_sheet_revisions | read | {"instance": ""} |
| revit | revit.list_view_filters | read | {"instance": ""} |
| revit | revit.list_scope_boxes | read | {"instance": ""} |
| revit | revit.list_reference_planes | read | {"instance": ""} |
| revit | revit.list_door_types | read | {"instance": ""} |
| revit | revit.list_window_types | read | {"instance": ""} |
| revit | revit.list_generic_models | read | {"instance": ""} |
| revit | revit.list_furniture | read | {"instance": ""} |
| revit | revit.list_dimensions | read | {"instance": ""} |
| revit | revit.list_legends | read | {"instance": ""} |
| revit | revit.set_parameter_by_name | write | {"elements": "", "grant": "", "parameter": "", "value": ""} |
| revit | revit.create_sheets | write | {"grant": "", "rows": ""} |
| revit | revit.renumber_rename | write | {"elements": "", "grant": "", "name_format": "", "number_format": ""} |
| excel | excel.list_workbooks | read | {} |
| excel | excel.list_worksheets | read | {"workbook": ""} |
| word | word.list_documents | read | {} |
| word | word.list_paragraphs | read | {"document": ""} |
| powerpoint | powerpoint.list_presentations | read | {} |
| powerpoint | powerpoint.list_slides | read | {"presentation": ""} |
| excel | excel.read_range | read | {"file": "", "range": "", "sheet": "Sheet1"} |
| excel | excel.write_range | write | {"format": "xlsx", "grant": "", "rows": ""} |

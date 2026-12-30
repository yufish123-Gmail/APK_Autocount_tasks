import unittest
import json
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import ANY, MagicMock, patch

import mgame_core as helper


class Clock:
    def __init__(self):
        self.now = 0
        self.waits = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


class AutomationTests(unittest.TestCase):

    def setUp(self):
        self.phone = MagicMock()
        self.trace = MagicMock()
        self.trace.allow_app_launch = False
        self.vision = MagicMock(task=helper.TASKS[0])


    def test_quiet_progress_is_silent_but_keeps_the_execution_log(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            quiet = helper.Trace("execute", quiet=True)
            verbose = helper.Trace("execute")
            with patch("builtins.print") as output:
                quiet.progress("round")
                quiet.record("task_complete", task="page", completed=5, total=5, stage="page")
                verbose.progress("round")
            output.assert_called_once_with("round", flush=True)
            self.assertEqual(quiet.execution_summary()["stages"]["page"]["progress"], "5/5")

    def test_execution_summary_preserves_confirmed_and_pending_results(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            trace = helper.Trace("execute")
            trace.stage = "browse10"
            trace.record("run_started", task="daily")
            trace.record("stage_started")
            self.assertEqual(trace.execution_summary()["status"], "running")
            self.assertEqual(trace.execution_summary()["active_stage"], "browse10")
            trace.record("stage_recovery", reason="recoverable")
            trace.record("usb_reconnect_wait")
            trace.record("timed_confirmed", after=302)
            trace.record("timed_verification_pending", pending=1)
            trace.record("stopped", reason="pending verification")
            summary = trace.execution_summary()
        self.assertEqual(summary["stages"]["browse10"],
                         {"status": "stopped", "recoveries": 1, "confirmed": 1, "pending_verification": 1})
        self.assertEqual(summary["last_confirmed_chances"], 302)
        self.assertEqual(summary["usb_waits"], 1)
        self.assertEqual(summary["stop_reason"], "pending verification")
        self.assertEqual(summary["status"], "stopped")
        self.assertNotIn("active_stage", summary)

    def test_execution_summary_preserves_app_jump_total_changes(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            trace = helper.Trace("execute")
            trace.stage = "appjump"
            trace.record("app_jump_progress", completed=7, total=8)
            trace.record("app_jump_restart_mgame", reason="recheck")
            trace.record("app_jump_progress", completed=7, total=7)
            appjump = trace.execution_summary()["stages"]["appjump"]
        self.assertEqual(appjump, {"progress": "7/7", "recoveries": 1, "initial_total": 8})

    def test_daily_runs_daily_stages_then_app_jump_in_one_trace(self):
        visions = [self.vision]
        settled = {"page"}
        with patch.object(helper, "run_stages") as run:
            self.assertFalse(helper.run_requested_tasks(self.phone, self.trace, "daily", visions, settled))
        self.assertEqual([entry.args for entry in run.call_args_list], [
            (self.phone, self.trace, "all", visions, settled),
            (self.phone, self.trace, "appjump", [], set()),
        ])
        self.trace.record.assert_called_once_with("phase_transition", previous="all", next="appjump", elapsed_seconds=ANY)

    def test_daily_records_pending_verification_and_still_runs_app_jump(self):
        self.trace.stage = "browse10"
        with patch.object(helper, "run_stages", side_effect=[helper.VerificationRequired("pending"), None]) as run:
            self.assertTrue(helper.run_requested_tasks(self.phone, self.trace, "daily", [], set()))

        self.assertEqual([entry.args[2] for entry in run.call_args_list], ["all", "appjump"])
        self.trace.record.assert_any_call("phase_pending", reason="pending")
        self.trace.snapshot.assert_called_once_with(self.phone, "phase-pending")
        self.phone.recover_mgame_main.assert_called_once()

    def test_daily_continues_app_jump_after_the_final_browse_sweep(self):
        self.trace.stage = None
        failure = helper.RoundUnsettled("two pending browse groups")
        with patch.object(helper, "run_stages", side_effect=[failure, None]) as run:
            self.assertTrue(helper.run_requested_tasks(self.phone, self.trace, "daily", [], set()))
        self.assertEqual([entry.args[2] for entry in run.call_args_list], ["all", "appjump"])
        self.trace.record.assert_any_call("phase_pending", reason=str(failure))

    def test_daily_does_not_retry_an_unconfirmed_browse_reward_before_app_jump(self):
        self.trace.stage = "browse10"
        error = helper.RewardUnconfirmed(138, 2, 138)
        with patch.object(helper, "run_stages", side_effect=[error, None]) as run:
            self.assertTrue(helper.run_requested_tasks(self.phone, self.trace, "daily", [], set()))
        self.assertEqual([entry.args[2] for entry in run.call_args_list], ["all", "appjump"])
        self.trace.record.assert_any_call("phase_pending", reason=str(error))
        self.trace.snapshot.assert_called_once_with(self.phone, "phase-pending")

    def test_summary_reads_final_chances_from_stage_screenshot_only(self):
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        component = (helper.MGAME, "TaskList")
        with (
            TemporaryDirectory() as directory,
            patch.object(helper, "ROOT", Path(directory)),
            patch.object(helper.Vision, "match", side_effect=[True, None]),
            patch.object(helper, "recognize_timed_count", return_value=149) as recognize,
        ):
            trace = helper.Trace("execute", quiet=True)
            trace.stage = "appjump"
            trace.record("stage_started", stage="appjump")
            trace.snapshot(self.phone, "stage-end", image=frame, component=component)
            summary = trace.execution_summary()
            self.assertEqual(summary["ending_screenshot"], "screen-001-stage-end.jpg")
            self.assertEqual(summary["ending_chances"], 149)
            self.assertEqual(summary["stages"]["appjump"]["ending_chances"], 149)
            self.assertEqual(summary["stages"]["appjump"]["ending_screenshot"], "screen-001-stage-end.jpg")

            trace.stage = "page"
            trace.record("stage_started", stage="page")
            trace.snapshot(self.phone, "stage-end", image=frame, component=component)
            summary = trace.execution_summary()
            self.assertEqual(summary["ending_screenshot"], "screen-002-stage-end.jpg")
            self.assertNotIn("ending_chances", summary)

        recognize.assert_called_once()
        self.phone.capture.assert_not_called()

    def test_execution_summary_accumulates_deferred_stage_time_and_recoveries(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            trace = helper.Trace("execute")
            trace.stage = "page"
            trace.record("browse_round_restarting")
            trace.record("stage_deferred", reason="legacy entry")
            trace.record("stage_deferred", reason="round did not settle", elapsed_seconds=11.2)
            trace.record("ad_recovery")
            trace.record("stage_finished", elapsed_seconds=8.9)
            trace.stage = "games"
            trace.record("game60_recovery")
            summary = trace.execution_summary()

        self.assertEqual(summary["stages"]["page"],
                         {"status": "processed", "elapsed_seconds": 20.1, "round_restarts": 1, "ad_recoveries": 1})
        self.assertEqual(summary["stages"]["games"], {"game_return_recoveries": 1})

    def test_daily_summary_keeps_evidence_for_each_unsettled_stage(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            trace = helper.Trace("execute", quiet=True)
            trace.record("stage_unsettled", stage="page", reason="round pending")
            trace.record("screenshot", stage="page", state="stage-unsettled", file="page.jpg")
            trace.record("app_start_declined", stage="page")
            trace.record("stage_unsettled", stage="browse10", reason="verification")
            trace.record("screenshot", stage="browse10", state="phase-pending", file="browse.jpg", chances=138)
            trace.record("run_finished", status="pending", elapsed_seconds=200)
            summary = trace.execution_summary()

        self.assertEqual(summary["pending_stages"], ["page", "browse10"])
        self.assertEqual(summary["stages"]["page"]["pending_screenshot"], "page.jpg")
        self.assertEqual(summary["stages"]["page"]["status"], "pending")
        self.assertEqual(summary["stages"]["page"]["launch_prompts_declined"], 1)
        self.assertEqual(summary["stages"]["browse10"]["pending_screenshot"], "browse.jpg")
        self.assertEqual(summary["stages"]["browse10"]["pending_chances"], 138)

    def test_app_jump_summary_distinguishes_full_progress_from_chances(self):
        with TemporaryDirectory() as directory, patch.object(helper, "ROOT", Path(directory)):
            trace = helper.Trace("execute", quiet=True)
            trace.stage = "appjump"
            trace.record("screenshot", state="app-jump-start", file="start.jpg", chances=138)
            trace.record("screenshot", state="app-jump-start", file="retry.jpg", chances=140)
            trace.record("app_jump_progress", completed=8, total=8)
            trace.record("screenshot", state="stage-end", file="result.jpg", chances=138)
            appjump = trace.execution_summary()["stages"]["appjump"]
        self.assertEqual(appjump["progress"], "8/8")
        self.assertEqual(appjump["starting_chances"], 138)
        self.assertEqual(appjump["chances_delta"], 0)

    def test_recovery_retries_only_the_current_stage(self):
        second = MagicMock(task=helper.TASKS[1])
        with patch.object(helper, "finish_task", side_effect=[None, helper.CaptureUnavailable("busy"), None]) as finish:
            helper.run_stages(self.phone, self.trace, "page", [self.vision, second], set())
        self.assertEqual([call.args[1] for call in finish.call_args_list], [self.vision, second, second])
        self.phone.recover_mgame_main.assert_called_once_with(second, self.trace)
        finished = [call.kwargs for call in self.trace.record.call_args_list if call.args[0] == "stage_finished"]
        self.assertEqual([entry["recoveries"] for entry in finished], [0, 1])

    def test_game_stage_reports_persistent_verification_without_restarting(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.VERIFICATION_ACTIVITY]
        with patch.object(helper, "finish_games", side_effect=helper.LandingUnconfirmed("list timeout")):
            with self.assertRaises(helper.VerificationRequired):
                helper.run_stages(self.phone, self.trace, "games", [], set())
        self.phone.recover_mgame_main.assert_not_called()
        self.trace.record.assert_any_call("verification_required", activity=helper.VERIFICATION_ACTIVITY)

    def test_progress_skips_ocr_only_when_fresh_pixels_and_task_match(self):
        self.trace.directory = Path("runs")
        self.trace.last_progress = None
        self.vision.task_title.return_value = (35, 20, 100, 40)
        image = helper.np.full((80, 300, 3), 255, dtype=helper.np.uint8)
        image[24:34, 117:123] = 0
        changed = image.copy()
        changed[30:39, 125:131] = 0
        with patch.object(helper, "read_ocr", side_effect=["1/5", "2/5", "2/10"]) as ocr:
            self.assertEqual(helper.read_progress(image, self.vision, self.trace, "settled"), (1, 5))
            self.assertEqual(helper.read_progress(image.copy(), self.vision, self.trace, "before-tap"), (1, 5))
            self.assertEqual(helper.read_progress(changed, self.vision, self.trace, "changed"), (2, 5))
            self.vision.task = helper.TASKS[1]
            self.assertEqual(helper.read_progress(changed, self.vision, self.trace, "other-task"), (2, 10))
        self.assertEqual(ocr.call_count, 3)
        self.trace.record.assert_any_call("progress", completed=1, total=5, ocr_reused_from="progress-settled.png")

    def test_progress_retries_with_dark_strokes_when_orange_mask_removes_them(self):
        self.trace.last_progress = None
        self.vision.task_title.return_value = (35, 20, 100, 40)
        image = helper.np.full((80, 300, 3), 255, dtype=helper.np.uint8)
        image[24:34, 117:123] = (45, 90, 107)
        with patch.object(helper, "read_ocr", side_effect=["3,5", "3/5"]) as ocr:
            self.assertEqual(helper.read_progress(image, self.vision, self.trace, "highlight"), (3, 5))
            self.assertEqual(helper.read_progress(image.copy(), self.vision, self.trace, "before-tap"), (3, 5))
        first, retry = ocr.call_args_list
        self.assertTrue(helper.np.all(first.args[1] == 255))
        self.assertTrue(helper.np.any(retry.args[1] == 0))
        self.assertEqual(retry.args[2], "progress-highlight-dark.png")

    def test_progress_can_read_the_verified_title_when_a_standalone_ratio_is_unreadable(self):
        self.trace.last_progress = None
        self.vision.task_title.return_value = (35, 20, 100, 40)
        image = helper.np.full((80, 300, 3), 255, dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["", "浏览页面领奖励 （1/5）"]) as ocr:
            self.assertEqual(helper.read_progress(image, self.vision, self.trace, "settled"), (1, 5))
        self.assertEqual(ocr.call_args.args[2], "progress-settled-title.png")

    def test_find_task_handles_reward_that_appeared_after_recovery(self):
        popup, task_page = object(), object()
        self.phone.frame.return_value = popup
        self.vision.identify.return_value = ("reward", None)
        with patch.object(helper, "dismiss_reward", return_value=("reward", (task_page, "task", None))):
            self.assertIs(helper.find_task(self.phone, self.vision, self.trace), task_page)
        self.trace.snapshot.assert_called_once_with(self.phone, "list-late-reward", image=popup)
        self.phone.scroll.assert_not_called()

    def test_game_center_requires_the_title_and_both_sections(self):
        frame = helper.np.full((2400, 1080, 3), 255, dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["玩游戏 最近在玩 好游推荐", "玩游戏 最近在玩", ""]):
            self.assertTrue(helper.is_game_center(frame, self.trace))
            self.assertFalse(helper.is_game_center(frame, self.trace))
            self.assertFalse(helper.is_game_center(frame, self.trace))

    def test_game_center_requires_the_shortcut_overlay_to_clear_before_handoff(self):
        overlay = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        ready = object()
        title = (85, 1304, 477, 1386)
        close = (953, 1186, 1010, 1245)
        self.phone.foreground_component.return_value = [helper.MGAME, helper.PROMO_WEBVIEW]
        labels = json.dumps([{"text": label, "box": [0, 0, 1, 1]} for label in helper.GAME_CENTER_LABELS])
        for resolved in (True, False):
            with self.subTest(resolved=resolved):
                self.phone.reset_mock()
                self.trace.reset_mock()
                self.phone.frame.side_effect = [overlay, ready]
                self.vision.match.side_effect = lambda img, name, *_args: (
                    {"game_center_shortcut_title": title, "game_center_shortcut_close": close if resolved else None}.get(name)
                    if img is overlay else None
                )
                with (
                    patch.object(helper, "Vision", return_value=self.vision),
                    patch.object(helper, "read_ocr", return_value=labels),
                    patch.object(helper, "time", Clock()),
                ):
                    if resolved:
                        helper.open_game_center(self.phone, self.trace)
                    else:
                        with self.assertRaisesRegex(helper.Stop, "关闭按钮"):
                            helper.open_game_center(self.phone, self.trace)
                if resolved:
                    self.phone.tap.assert_called_once_with((981, 1215))
                    self.trace.record.assert_any_call("game_center_ready")
                else:
                    self.phone.tap.assert_not_called()
                    self.trace.record.assert_not_called()

    def test_game_center_reads_a_shortcut_button_in_its_own_region(self):
        overlay = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        self.phone.frame.side_effect = [overlay, object()]
        self.phone.foreground_component.return_value = [helper.MGAME, helper.PROMO_WEBVIEW]
        self.vision.match.return_value = None
        title = json.dumps([{"text": "桌面入口提示", "box": [110, 1300, 460, 1370]}])
        button = json.dumps([{"text": "不 需 要", "box": [270, 90, 530, 200]}])
        ready = json.dumps([{"text": label, "box": [0, 0, 1, 1]} for label in helper.GAME_CENTER_LABELS])
        with (
            patch.object(helper, "Vision", return_value=self.vision),
            patch.object(helper, "read_ocr", side_effect=[title, button, ready]),
            patch.object(helper, "time", Clock()),
        ):
            helper.open_game_center(self.phone, self.trace)
        self.phone.tap.assert_called_once_with((320, 2142))
        self.trace.record.assert_any_call("game_center_ready")

    def test_game_center_stops_before_reading_the_verification_overlay(self):
        main = helper.MGAME_MAIN.split("/", 1)
        verification = [helper.MGAME, helper.VERIFICATION_ACTIVITY]
        self.phone.foreground_component.side_effect = [main, main, verification]
        self.phone.frame.side_effect = [object(), object()]
        self.vision.match.return_value = None
        links = json.dumps([{"text": "游戏中心", "box": [600, 2100, 740, 2180]}])
        with (
            patch.object(helper, "Vision", return_value=self.vision),
            patch.object(helper, "read_ocr", return_value=links) as ocr,
            patch.object(helper, "time", Clock()),
        ):
            with self.assertRaises(helper.VerificationRequired):
                helper.open_game_center(self.phone, self.trace)
        ocr.assert_called_once()
        self.phone.tap.assert_called_once_with((670, 2140))

    def test_resume_recovers_only_from_recognized_exchange_store(self):
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        home = object()
        for activity, labels, should_recover in (
            (helper.MSC_ACTIVITY, "兑换记录  我能兑换的\n价格排序", True),
            (helper.MSC_ACTIVITY, "兑换记录  价格排序", False),
            ("other.Activity", "兑换记录 我能兑换的 价格排序", False),
        ):
            with self.subTest(activity=activity, labels=labels):
                phone = MagicMock()
                phone.foreground_component.return_value = [helper.MGAME, activity]
                phone.frame.side_effect = [frame, home]
                with (
                    patch.object(helper, "Vision", return_value=self.vision),
                    patch.object(helper, "close_share_dialog", return_value=False),
                    patch.object(helper, "close_ad_webview", return_value=False),
                    patch.object(helper, "is_ranked_promo", return_value=False),
                    patch.object(helper, "is_store_detail", return_value=False),
                    patch.object(helper, "read_ocr", return_value=labels),
                    patch.object(helper, "time", Clock()),
                ):
                    self.vision.identify.return_value = ("unknown", None)
                    resumed = helper.resume_browsing(phone, self.trace)
                if should_recover:
                    self.assertIs(resumed, home)
                    phone.recover_mgame_main.assert_called_once_with(self.vision, self.trace)
                else:
                    self.assertIs(resumed, frame)
                    phone.recover_mgame_main.assert_not_called()
                phone.tap.assert_not_called()

    def test_app_start_prompt_declines_only_the_recognized_system_dialog(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        labels = [
            {"text": "启 动 应 用", "box": [357, 75, 550, 122]},
            {"text": "始 终 允 许", "box": [591, 415, 775, 461]},
            {"text": "拒 绝", "box": [181, 415, 271, 459]},
        ]
        unexpected = [helper.APP_LOCK, "other.Activity"]
        for ocr, component, should_decline in (
            (labels, helper.APP_START_PROMPT, True),
            (labels[:2], helper.APP_START_PROMPT, False),
            (labels, unexpected, False),
        ):
            with self.subTest(ocr=ocr, component=component):
                phone = MagicMock()
                phone.capture.return_value = image
                phone.foreground_component.side_effect = [helper.APP_START_PROMPT, component]
                with patch.object(helper, "read_ocr", return_value=json.dumps(ocr)):
                    self.assertEqual(helper.dismiss_app_start_prompt(phone, self.trace), should_decline)
                if should_decline:
                    phone.adb_call.assert_called_once_with("shell", "input", "tap", "311", "2187")
                else:
                    phone.adb_call.assert_not_called()

    def test_blocked_browse_uses_the_confirmed_prompt_capture_as_evidence(self):
        self.trace.allow_app_launch = False
        self.phone.foreground_component.return_value = helper.APP_START_PROMPT
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "dismiss_app_start_prompt", return_value=True) as dismiss,
        ):
            self.assertTrue(helper.browse_external(self.phone, self.vision, self.trace))
        dismiss.assert_called_once_with(self.phone, self.trace)
        self.trace.snapshot.assert_not_called()
        self.phone.return_to_mgame.assert_not_called()

    def test_settlement_leaves_the_reward_in_place_if_the_lock_has_closed(self):
        reward = object()
        self.phone.frame.side_effect = [helper.ForegroundChanged(), reward]
        self.phone.foreground.side_effect = [helper.APP_LOCK, helper.MGAME]
        self.vision.match.return_value = None
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "dismiss_app_start_prompt", return_value=False),
            patch.object(helper, "observe", return_value=("reward", None)),
        ):
            result = helper.wait_for_page(self.phone, self.vision, {"reward"}, trace=self.trace, settling=True)
        self.assertEqual(result, (reward, "reward", None))
        self.trace.snapshot.assert_not_called()
        self.phone.return_to_mgame.assert_not_called()

    def test_promo_landing_declines_a_confirmed_start_prompt_before_timeout(self):
        self.phone.frame.side_effect = helper.ForegroundChanged("dialog")
        self.phone.foreground.return_value = helper.APP_LOCK
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "dismiss_app_start_prompt", return_value=True) as dismiss,
        ):
            with self.assertRaisesRegex(helper.LandingUnconfirmed, "重新核对任务进度"):
                helper.wait_for_page(
                    self.phone, self.vision, {"ad", "promo_landing"}, timeout=18, trace=self.trace,
                )
        dismiss.assert_called_once_with(self.phone, self.trace)
        self.assertEqual(clock.now, 0)
        self.phone.return_to_mgame.assert_not_called()

    def test_app_start_prompt_allows_one_retry_for_a_late_dialog_frame(self):
        self.phone.foreground_component.return_value = helper.APP_START_PROMPT
        self.phone.capture.return_value = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        labels = [
            {"text": "启动应用", "box": [400, 20, 500, 40]},
            {"text": "始终允许", "box": [610, 420, 760, 460]},
            {"text": "拒绝", "box": [170, 415, 270, 459]},
        ]
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "read_ocr", side_effect=["[]", helper.json.dumps(labels)]),
        ):
            self.assertTrue(helper.dismiss_app_start_prompt(self.phone, self.trace))
        self.assertEqual(clock.waits, [0.35])
        self.phone.adb_call.assert_called_once_with("shell", "input", "tap", "305", "2187")

    def test_app_start_approval_requires_opt_in_and_the_expected_destination(self):
        package = helper.APP_JUMP_TARGETS["QQ音乐"]
        targets = {"QQ音乐": package}
        self.phone.foreground_component.return_value = helper.APP_START_PROMPT
        self.phone.capture.return_value = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        labels = [
            {"text": "启 动 应 用", "box": [380, 20, 500, 40]},
            {"text": "美 团 想 要 打 开 QQ 音 乐， 是 否 允 许？", "box": [70, 190, 750, 230]},
            {"text": "始 终 允 许", "box": [610, 420, 760, 460]},
            {"text": "拒 绝", "box": [170, 415, 270, 459]},
        ]
        self.assertFalse(helper.respond_to_app_start_prompt(self.phone, self.trace, launch_targets=targets))
        self.phone.capture.assert_not_called()
        self.trace.allow_app_launch = True
        with patch.object(helper, "time", Clock()), patch.object(helper, "read_ocr", return_value=json.dumps(labels)):
            self.assertFalse(helper.respond_to_app_start_prompt(
                self.phone, self.trace, launch_targets={"UC浏览器": "com.UCMobile"},
            ))
            self.phone.adb_call.assert_not_called()
            self.assertEqual(
                helper.respond_to_app_start_prompt(self.phone, self.trace, launch_targets=targets), package,
            )
        self.phone.adb_call.assert_called_once_with("shell", "input", "tap", "770", "2180")
        self.trace.record.assert_any_call("app_start_allowed", package=package, point=(770, 2180))

    def test_reward_progress_is_rechecked_before_another_ad_is_opened(self):
        frame = object()
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "dismiss_reward", return_value=(None, None)),
            patch.object(helper, "find_task", return_value=frame),
            patch.object(helper, "read_progress", side_effect=[(0, 2), (0, 2), (1, 2)]),
            patch.object(helper, "timed_count", return_value=10),
            patch.object(helper, "browse_one", side_effect=[("reward", None), ("reward_final", None)]) as browse,
        ):
            helper.finish_task(self.phone, self.vision, self.trace)
        self.assertEqual([call.args[-1] for call in browse.call_args_list], [(0, 2), (1, 2)])
        self.assertEqual(clock.waits, [0.6])
        self.trace.record.assert_any_call("round_progress_recheck", completed=0, expected=1, total=2)

    def test_reward_with_stale_progress_reopens_the_list_without_repeating_the_round(self):
        clock = Clock()
        for refreshed in ((1, 2), (0, 2)):
            with self.subTest(refreshed=refreshed):
                self.phone.reset_mock()
                with (
                    patch.object(helper, "time", clock),
                    patch.object(helper, "dismiss_reward", return_value=(None, None)),
                    patch.object(helper, "find_task", return_value=object()),
                    patch.object(helper, "read_progress", side_effect=[(0, 2)] * 9 + [refreshed]),
                    patch.object(helper, "timed_count", side_effect=[10, 12, 12]),
                    patch.object(helper, "browse_one", side_effect=[("reward", None), ("reward_final", None)]) as browse,
                ):
                    if refreshed == (1, 2):
                        helper.finish_task(self.phone, self.vision, self.trace)
                        self.assertEqual([call.args[-1] for call in browse.call_args_list], [(0, 2), (1, 2)])
                    else:
                        with self.assertRaises(helper.RoundUnsettled):
                            helper.finish_task(self.phone, self.vision, self.trace)
                        browse.assert_called_once()
                self.phone.recover_mgame_main.assert_called_once_with(self.vision, self.trace)

    def test_forward_progress_jump_requests_a_fresh_stage_read(self):
        with (
            patch.object(helper, "dismiss_reward", return_value=(None, None)),
            patch.object(helper, "find_task", return_value=object()),
            patch.object(helper, "read_progress", side_effect=[(7, 10), (9, 10)]),
            patch.object(helper, "browse_one", return_value=("reward", None)) as browse,
            self.assertRaises(helper.LandingUnconfirmed),
        ):
            helper.finish_task(self.phone, self.vision, self.trace)

        browse.assert_called_once()
        self.trace.record.assert_any_call("round_progress_advanced", expected=8, completed=9, total=10)

    def test_reward_animation_gets_a_fresh_progress_read_before_any_restart(self):
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "dismiss_reward", return_value=(None, None)),
            patch.object(helper, "find_task", return_value=object()),
            patch.object(helper, "read_progress", side_effect=[(0, 2), helper.CountUnreadable("obscured"), (1, 2)]),
            patch.object(helper, "timed_count", return_value=10),
            patch.object(helper, "browse_one", side_effect=[("reward", None), ("reward_final", None)]) as browse,
        ):
            helper.finish_task(self.phone, self.vision, self.trace)
        self.assertEqual([call.args[-1] for call in browse.call_args_list], [(0, 2), (1, 2)])
        self.assertEqual(clock.waits, [0.45])
        self.phone.restart_mgame.assert_not_called()
        self.trace.record.assert_any_call("round_progress_recapture", expected=1, total=2)

    def test_ad_with_obscured_close_uses_back_after_rechecking_the_foreground(self):
        component = [helper.MGAME, "ad.Activity"]
        self.phone.foreground_component.return_value = component
        self.vision.match.return_value = None
        clock = Clock()
        with (
            patch.object(helper, "observe", return_value=("ad", None)),
            patch.object(helper, "time", clock),
        ):
            helper.dismiss_ad(self.phone, self.vision, self.trace)
        self.assertGreaterEqual(clock.now, 5)
        self.phone.tap.assert_not_called()
        self.phone.back.assert_called_once_with()
        self.trace.snapshot.assert_called_once_with(
            self.phone, "ad-close-obscured", image=self.phone.frame.return_value, component=component,
        )

    def test_ad_already_replaced_by_reward_does_not_send_input(self):
        with patch.object(helper, "observe", return_value=("reward", None)):
            helper.dismiss_ad(self.phone, self.vision, self.trace)
        self.phone.tap.assert_not_called()
        self.phone.back.assert_not_called()
        self.trace.record.assert_called_once_with("ad_changed_before_dismiss", state="reward")

    def test_wechat_landing_recognition_requires_the_confirmed_ad_activity(self):
        package = helper.WECHAT_AD[0]
        self.assertTrue(helper.is_landing_app(helper.WECHAT_AD, helper.LANDING_APPS))
        self.assertFalse(helper.is_landing_app([package, "com.tencent.mm.ui.LauncherUI"], helper.LANDING_APPS))

    def test_external_ad_waits_for_the_confirmed_activity_before_starting_the_timer(self):
        clock = Clock()
        package = helper.WECHAT_AD[0]
        self.phone.foreground_component.side_effect = lambda: (
            [package, "com.tencent.mm.ui.LauncherUI"] if clock.now < 0.4 else helper.WECHAT_AD
        )
        with patch.object(helper, "time", clock):
            self.assertFalse(helper.browse_external(self.phone, self.vision, self.trace, seconds=5))
        self.assertEqual(clock.waits[0], 0.4)
        self.assertGreaterEqual(clock.now, 7.4)
        self.assertLess(clock.now, 7.8)
        self.phone.return_to_mgame.assert_called_once_with()

    def test_novel_ad_requires_the_observed_activity_and_task(self):
        package = helper.BROWSE_NOVEL_AD[0]
        self.trace.allow_app_launch = False
        for key, component, expected in (
            (0, helper.BROWSE_NOVEL_AD, True),
            (1, helper.BROWSE_NOVEL_AD, True),
            (1, [package, "other.Activity"], False),
            (2, helper.BROWSE_NOVEL_AD, False),
        ):
            with self.subTest(task=key, component=component):
                self.phone.reset_mock()
                self.vision.task = helper.TASKS[key]
                self.phone.foreground_component.return_value = component
                clock = Clock()
                with patch.object(helper, "time", clock):
                    if expected:
                        self.assertFalse(helper.browse_external(self.phone, self.vision, self.trace))
                        self.assertGreaterEqual(clock.now, self.vision.task.seconds + 2)
                        self.phone.return_to_mgame.assert_called_once_with()
                    else:
                        with self.assertRaises(helper.LandingUnconfirmed):
                            helper.browse_external(self.phone, self.vision, self.trace)
                        self.phone.return_to_mgame.assert_not_called()

    def test_live_exit_closes_the_visible_layers_before_the_room(self):
        products, follow, room = object(), object(), object()
        targets = {(products, "live_products_close"): (982, 480, 1046, 544),
                   (follow, "live_follow_heading"): (262, 1691, 828, 1754),
                   (follow, "live_follow_close"): (993, 1603, 1030, 1637),
                   (room, "live_exit"): (977, 159, 1023, 203)}
        component = [helper.MGAME, helper.PROMO_LIVE]
        self.phone.foreground_component.side_effect = [component] * 6 + [[helper.MGAME, "list.Activity"]]
        self.phone.frame.side_effect = [products, follow, room]
        self.vision.match.side_effect = lambda image, name, *_args, **_kwargs: targets.get((image, name))
        with patch.object(helper, "time", Clock()):
            helper.close_promo_live(self.phone, self.vision, self.trace)
        self.assertEqual([call.args[0] for call in self.phone.tap.call_args_list],
                         [(1014, 512), (1011, 1620), (1000, 181)])

    def test_game_return_uses_confirmed_main_activity_without_waiting_for_game_exit(self):
        self.phone.foreground_component.return_value = helper.MGAME_MAIN.split("/", 1)
        self.vision.identify.return_value = ("unknown", None)
        clock = Clock()
        with patch.object(helper, "time", clock), patch.object(helper, "game60_panel") as panel:
            self.assertIs(helper.return_game60_panel(self.phone, self.vision, self.trace), panel.return_value)
        panel.assert_called_once_with(self.phone, self.vision, self.trace)
        self.trace.record.assert_called_once_with("game60_return_via_main")
        self.phone.back.assert_not_called()
        self.assertEqual(clock.waits, [])

    def test_game_return_closes_only_the_confirmed_coupon_layer(self):
        component = [helper.MGAME, helper.GAME_ACTIVITY]
        self.phone.foreground_component.return_value = component
        self.vision.identify.side_effect = [("unknown", None), ("list", None)]
        targets = {"game60_coupon_banner": (57, 140, 316, 207), "game60_coupon_dismiss": (290, 421, 791, 502)}
        self.vision.match.side_effect = lambda _image, name, *_args: targets.get(name)
        with patch.object(helper, "time", Clock()):
            helper.return_game60_panel(self.phone, self.vision, self.trace)
        self.phone.tap.assert_called_once_with((540, 461))
        self.phone.back.assert_not_called()
        self.trace.snapshot.assert_called_once_with(
            self.phone, "game-coupon-dismissed", image=self.phone.frame.return_value, component=component,
        )

    def test_game_return_welcome_coupon_requires_both_title_and_close(self):
        image = object()
        title = (331, 954, 743, 1041)
        close = (496, 1871, 584, 1972)
        for matches, expected in (
            ({"game60_welcome_coupon_close": close}, None),
            ({"game60_welcome_coupon_title": title}, None),
            ({"game60_welcome_coupon_title": title, "game60_welcome_coupon_close": close}, close),
        ):
            self.vision.match.side_effect = lambda _image, name, *_args: matches.get(name)
            self.assertEqual(helper.game60_coupon_close(self.vision, image), expected)

    def test_game_return_recovers_immediately_when_an_update_blocks_the_exit(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.GAME_ACTIVITY]
        self.vision.identify.return_value = ("unknown", None)
        self.vision.match.side_effect = lambda _image, name, *_args: (
            (265, 1098, 811, 1152) if name == "game60_update_required" else None
        )
        clock = Clock()
        with patch.object(helper, "time", clock):
            with self.assertRaisesRegex(helper.Stop, "游戏显示更新提示"):
                helper.return_game60_panel(self.phone, self.vision, self.trace)
        self.phone.back.assert_not_called()
        self.phone.tap.assert_not_called()
        self.assertEqual(clock.waits, [])

    def test_game_return_shortens_the_wait_only_for_a_clear_exit_capsule(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.GAME_ACTIVITY]
        self.vision.identify.return_value = ("unknown", None)
        capsule = (950, 62, 1026, 140)

        for clear in (True, False):
            with self.subTest(clear=clear):
                clock = Clock()
                self.phone.reset_mock()

                def match(_image, name, _region, threshold, **_options):
                    if name == "game60_exit_capsule" and (clear or threshold == 0.90):
                        return capsule
                    return None

                self.vision.match.side_effect = match
                with patch.object(helper, "time", clock), patch.object(
                    helper, "wait_for_page", return_value=(object(), "list", None)
                ):
                    helper.return_game60_panel(self.phone, self.vision, self.trace)
                self.phone.back.assert_called_once_with()
                self.phone.tap.assert_called_once_with((988, 101))
                self.assertEqual(clock.now, 3 if clear else 6)

    def test_month_pay_closes_the_overlay_then_backs_out_of_the_recognized_home(self):
        home = [helper.MGAME, helper.MONTH_PAY_ACTIVITY]
        self.phone.foreground_component.return_value = home
        self.vision.match.side_effect = [(982, 345, 1030, 410), (58, 520, 510, 635), (99, 192, 334, 254)]

        with patch.object(helper, "time", Clock()):
            helper.leave_browse10_month(self.phone, self.vision, self.trace)

        self.phone.tap.assert_called_once_with((1006, 377))
        self.phone.back.assert_called_once_with()
        self.trace.record.assert_any_call("browse10_month_return", activity=helper.MONTH_PAY_ACTIVITY)

    def test_game_panel_rechecks_home_tabs_when_the_first_screenshot_is_still_loading(self):
        self.phone.foreground_component.return_value = helper.MGAME_MAIN.split("/", 1)
        self.vision.identify.return_value = ("unknown", None)
        self.phone.open_profile_from_main.side_effect = [False, True]
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "wait_for_page", return_value=("task panel", "list", None)) as wait,
        ):
            self.assertEqual(helper.game60_panel(self.phone, self.vision, self.trace), "task panel")
        self.assertEqual(self.phone.open_profile_from_main.call_count, 2)
        self.assertEqual(clock.waits, [0.5])
        wait.assert_called_once()

    def test_game_rechecks_the_same_row_before_replaying_in_foreground(self):
        self.trace.directory = Path("runs")
        self.phone.foreground_component.return_value = helper.MGAME_MAIN.split("/", 1)
        frame = self.phone.frame.return_value
        go = (900, "go", (900, 850, 960, 900))
        claim = (900, "claim", (900, 850, 960, 900))
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "game60_panel", return_value=frame),
            patch.object(helper, "scan_game60", side_effect=[(frame, go), (frame, go), (frame, claim), (frame, None)]) as scan,
            patch.object(helper, "game60_title"),
            patch.object(helper, "game60_rows"),
            patch.object(helper, "same_game60", side_effect=[go, claim]),
            patch.object(helper, "save_image"),
            patch.object(helper, "play_game60", return_value=frame) as play,
            patch.object(helper, "timed_count", return_value=10),
            patch.object(helper, "confirm_reward_count", return_value=(frame, 13)),
        ):
            helper.finish_games(self.phone, self.vision, self.trace)
        play.assert_called_once_with(self.phone, self.vision, self.trace, seconds=helper.GAME_WAIT_SECONDS, foreground=False)
        self.assertEqual([call.args[3] for call in scan.call_args_list], ["either"] * 4)
        self.assertEqual(clock.waits, [5, 2])
        self.trace.record.assert_any_call("game60_confirmed", before=10, after=13)

    def test_browse_verification_stops_without_input_or_retry(self):
        for activity in helper.BROWSE_VERIFICATION_ACTIVITIES:
            with self.subTest(activity=activity):
                component = [helper.MGAME, activity]
                self.phone.foreground_component.return_value = component
                with self.assertRaises(helper.VerificationRequired):
                    helper.browse10_landing(self.phone, self.vision, self.trace)
                self.trace.snapshot.assert_called_with(self.phone, "verification-required", component=component)
        self.phone.tap.assert_not_called()
        self.phone.back.assert_not_called()

    def test_repeatedly_blocked_page_ad_restarts_once_and_rechecks_progress(self):
        returned_page = (object(), "task", None)
        with (
            patch.object(helper, "dismiss_reward", return_value=(None, None)),
            patch.object(helper, "find_task", return_value=object()) as find,
            patch.object(helper, "read_progress", side_effect=[(3, 4)] * 4) as progress,
            patch.object(helper, "timed_count", return_value=10),
            patch.object(helper, "browse_one", side_effect=[(None, returned_page), (None, returned_page), ("reward_final", None)]) as browse,
        ):
            helper.finish_task(self.phone, self.vision, self.trace)
        self.phone.restart_mgame.assert_called_once_with(self.vision, self.trace)
        self.assertEqual(progress.call_args.args[-1], "page-restart-4")
        self.assertEqual([call.args[-1] for call in browse.call_args_list], [(3, 4)] * 3)
        self.assertEqual([call.kwargs.get("page") for call in find.call_args_list], [None, returned_page, returned_page, None])
        self.trace.record.assert_any_call("task_complete", task="page", completed=4, total=4)

    def test_blocked_ad_retry_does_not_reuse_a_transient_task_row(self):
        frame = object()
        pages = [(frame, "ad", None), (frame, "ad", None), (frame, "task", None)]
        with (
            patch.object(helper, "tap_verified", return_value=frame),
            patch.object(helper, "wait_for_page", side_effect=pages),
            patch.object(helper, "browse_external", return_value=True),
            patch.object(helper, "dismiss_ad"),
        ):
            self.assertEqual(helper.browse_one(self.phone, self.vision, self.trace, frame, (0, 5)), (None, None))

        self.trace.record.assert_called_once_with("blocked_ad_retry", task="page")

    def test_page_retry_keeps_the_late_reward_instead_of_returning_to_the_list(self):
        self.trace.directory = Path("runs")
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        pages = [(frame, "ad", None), (frame, "ad", None), (frame, "reward_final", None)]
        with (
            patch.object(helper, "tap_verified", return_value=frame),
            patch.object(helper, "wait_for_page", side_effect=pages) as wait,
            patch.object(helper, "browse_external", return_value=True),
            patch.object(helper, "dismiss_ad"),
            patch.object(helper, "save_image"),
        ):
            self.assertEqual(helper.browse_one(self.phone, self.vision, self.trace, frame, (4, 5)), ("reward_final", None))
        self.assertIn("reward_final", wait.call_args.args[2])
        self.trace.record.assert_any_call("confirmed", task="page", reward_chances=2)

    def test_elephant_cancellation_only_taps_the_verified_close_control(self):
        component = [helper.MGAME, helper.VERIFICATION_ACTIVITY]
        self.phone.foreground_component.return_value = component
        self.vision.match.return_value = (944, 677, 1006, 735)
        with patch.object(helper, "game60_panel", return_value="panel"):
            self.assertEqual(helper.close_elephant_verification(self.phone, self.vision, self.trace), "panel")
        self.phone.tap.assert_called_once_with((975, 706))
        self.phone.recover_mgame_main.assert_called_once_with(self.vision, self.trace)
        self.trace.record.assert_called_once_with("elephant_verification_close_tapped", point=(975, 706))

    def test_elephant_cancellation_rechecks_the_reward_without_reopening_the_row(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.VERIFICATION_ACTIVITY]
        target = object()
        pending = []
        with (
            patch.object(helper, "load_image", return_value=target),
            patch.object(helper, "close_elephant_verification", return_value="panel"),
            patch.object(helper, "scan_game60", return_value=("panel", (1000, "go", None))) as scan,
            patch.object(helper, "tap_browse10_row") as tap,
        ):
            with self.assertRaises(helper.VerificationRequired):
                helper.finish_browse10(self.phone, self.vision, self.trace, elephant_only=True, pending_verification=pending)
        self.assertEqual(pending, [target])
        self.assertIs(scan.call_args.kwargs["title"], target)
        tap.assert_not_called()
        self.trace.record.assert_called_with("elephant_unclaimed", action="go")

    def test_app_jump_matches_lowercase_qq_music_label_and_claim(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        claim = (878, 820, 1024, 860)
        go = (456, 820, 605, 860)
        image[820:860, 878:1024] = (0, 100, 230)
        ocr = helper.json.dumps([
            {"text": "UC 浏览器", "box": [8, 30, 245, 90]},
            {"text": "qq 音乐", "box": [8, 1300, 230, 1360]},
        ])
        with (
            patch.object(helper, "read_ocr", return_value=ocr),
            patch.object(self.vision, "match", side_effect=[None, go, claim, None]) as match,
        ):
            self.assertEqual(helper.app_jump_cards(image, (180, 700, 620, 755), self.vision, self.trace), {
                "com.UCMobile": ("UC浏览器", "go", go),
                "com.tencent.qqmusic": ("QQ音乐", "claim", claim),
            })
        self.assertEqual([call.args[2][0] for call in match.call_args_list], [454, 454, 876, 876])

    def test_app_jump_reuses_names_but_checks_the_button_on_each_frame(self):
        self.trace.directory = Path("runs")
        self.trace.ocr_samples = {}
        title = (180, 700, 620, 755)
        initial = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        updated = initial.copy()
        button = (456, 820, 605, 860)
        updated[820:860, 456:605] = (0, 100, 230)
        ocr = helper.json.dumps([{"text": "UC 浏览器", "box": [8, 30, 245, 90]}]).encode()
        with (
            patch.object(helper, "save_image"),
            patch.object(helper, "ocr_backend", return_value=ocr) as command,
            patch.object(self.vision, "match", side_effect=[None, button, button, None]),
        ):
            before = helper.app_jump_cards(initial, title, self.vision, self.trace)
            after = helper.app_jump_cards(updated, title, self.vision, self.trace)
        self.assertEqual(before["com.UCMobile"][1], "go")
        self.assertEqual(after["com.UCMobile"][1], "claim")
        command.assert_called_once()


    def test_home_profile_tab_requires_verified_labels_and_current_activity(self):
        main = helper.MGAME_MAIN.split("/", 1)
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        profile = {"text": "我的", "box": [944, 133, 998, 157]}
        recommend = {"text": "推荐", "box": [80, 133, 133, 157]}
        new_home = {"text": "首页", "box": [80, 133, 133, 157]}
        unrelated_home = {"text": "首页", "box": [430, 133, 490, 157]}
        for labels, components, expected in (
            ([profile], [main], False),
            ([profile, recommend], [main, [helper.MGAME, helper.PROMO_ACTIVITY]], False),
            ([profile, recommend], [main, main], True),
            ([profile, new_home], [main, main], True),
            ([profile, unrelated_home], [main], False),
        ):
            with self.subTest(labels=labels, components=components):
                self.phone.reset_mock()
                self.phone.foreground_component.side_effect = components
                with patch.object(helper, "read_ocr", return_value=helper.json.dumps(labels)):
                    actual = helper.open_profile_from_main(self.phone, frame, self.trace)
                self.assertEqual(actual, expected)
                if expected:
                    self.phone.tap.assert_called_once_with((971, 2325))
                else:
                    self.phone.tap.assert_not_called()

    def test_recovery_stops_after_three_stage_attempts(self):
        with patch.object(helper, "finish_task", side_effect=helper.LandingUnconfirmed("unknown")) as finish:
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.run_stages(self.phone, self.trace, "page", [self.vision], set())
        self.assertEqual(finish.call_count, 3)
        self.assertEqual(self.phone.recover_mgame_main.call_count, 2)
        self.assertFalse(any(call.args[0] == "stage_finished" for call in self.trace.record.call_args_list))

    def test_reward_mismatch_is_not_retried(self):
        with patch.object(helper, "finish_task", side_effect=helper.Stop("reward mismatch")) as finish:
            with self.assertRaises(helper.Stop):
                helper.run_stages(self.phone, self.trace, "page", [self.vision], set())
        finish.assert_called_once()
        self.phone.recover_mgame_main.assert_not_called()

    def test_usb_loss_waits_before_resuming_the_current_stage(self):
        disconnected = helper.DeviceDisconnected("device not found")
        with patch.object(helper, "finish_task", side_effect=[disconnected, None]) as finish:
            helper.run_stages(self.phone, self.trace, "page", [self.vision], set())
        self.assertEqual(finish.call_count, 2)
        self.phone.wait_for_usb.assert_called_once()
        self.phone.recover_mgame_main.assert_called_once_with(self.vision, self.trace)
        events = [call.args[0] for call in self.trace.record.call_args_list]
        self.assertLess(events.index("usb_reconnect_wait"), events.index("usb_reconnected"))
        self.assertLess(events.index("usb_reconnected"), events.index("stage_finished"))




    def test_settled_stage_is_not_executed(self):
        with patch.object(helper, "finish_task") as finish:
            helper.run_stages(self.phone, self.trace, "page", [self.vision], {"page"})
        finish.assert_not_called()

    def test_reward_dismissal_reuses_the_confirmed_task_page(self):
        image = object()
        self.vision.identify.return_value = ("reward", None)
        self.vision.match.return_value = (100, 200, 120, 220)
        with patch.object(helper, "wait_for_page", return_value=(image, "task", None)) as wait:
            dismissed, page = helper.dismiss_reward(self.phone, self.vision, self.trace)
            result = helper.find_task(self.phone, self.vision, self.trace, page=page)
        self.assertEqual(dismissed, "reward")
        self.assertIs(result, image)
        self.phone.tap.assert_called_once_with((110, 210))
        self.phone.frame.assert_called_once()
        wait.assert_called_once()

    def test_shared_plus_three_dialog_does_not_complete_an_unverified_task(self):
        vision = MagicMock(task=helper.TASKS[1])
        page = (object(), "list", None)
        with (
            patch.object(helper, "dismiss_reward", return_value=("reward_final", page)),
            patch.object(helper, "find_task", return_value=None) as find,
        ):
            helper.finish_task(self.phone, vision, self.trace, allow_missing=True)
        find.assert_called_once_with(self.phone, vision, self.trace, allow_missing=True, page=page)
        self.trace.record.assert_called_once_with("task_not_listed", task="goods")

    def test_promo_restart_checks_progress_before_another_tap(self):
        vision = MagicMock(task=helper.TASKS[2])
        frame = object()
        with (
            patch.object(helper, "dismiss_reward", return_value=(None, (frame, "task", None))),
            patch.object(helper, "find_task", return_value=frame),
            patch.object(helper, "read_progress", side_effect=[(0, 1), (0, 1), (0, 1), (1, 1)]),
            patch.object(helper, "timed_count", return_value=10),
            patch.object(helper, "browse_one", return_value=(None, None)) as browse,
        ):
            helper.finish_task(self.phone, vision, self.trace, allow_missing=True)
        self.phone.restart_mgame.assert_called_once_with(vision, self.trace)
        self.assertEqual(browse.call_count, 2)
        self.trace.record.assert_any_call("task_complete", task="promo", completed=1, total=1)

    def test_full_run_defers_unsettled_browsing_until_after_timed_stages(self):
        visions = [MagicMock(task=task) for task in helper.TASKS]
        for index, task in enumerate(helper.TASKS):
            with self.subTest(task=task.key):
                self.trace.reset_mock()
                outcomes = [None] * 4
                outcomes[index] = helper.RoundUnsettled(task.key)
                with (
                    patch.object(helper, "finish_task", side_effect=outcomes) as finish,
                    patch.object(helper, "finish_games"),
                    patch.object(helper, "finish_browse10"),
                    patch.object(helper, "finish_app_jump") as app_jump,
                ):
                    helper.run_stages(self.phone, self.trace, "all", visions, set())
                started = [call.kwargs["stage"] for call in self.trace.record.call_args_list
                           if call.args[0] == "stage_started"]
                self.assertEqual(started, ["page", "goods", "promo", "games", "browse10", "play20",
                                           "listen30", "watch60", task.key])
                app_jump.assert_not_called()
                self.assertFalse(finish.call_args.kwargs["allow_missing"])
                self.trace.record.assert_any_call("stage_deferred", reason=task.key, elapsed_seconds=ANY)
                self.trace.record.assert_called_with("all_stages_finished")

    def test_full_run_handles_independent_stages_before_handing_off_verification(self):
        calls = []
        blocked_row = object()

        def finish_timed(phone, vision, trace, rule, *, continue_after_verification=False, pending_verification=None):
            calls.append((rule, continue_after_verification))
            if rule != "browse10":
                return
            if continue_after_verification:
                if calls.count(("browse10", True)) == 1:
                    pending_verification.append(blocked_row)
                    raise helper.LandingUnconfirmed("other landing changed")
                self.assertEqual(pending_verification, [blocked_row])
            raise helper.VerificationRequired("manual verification")

        with patch.object(helper, "finish_games"), patch.object(helper, "finish_browse10", side_effect=finish_timed):
            with self.assertRaises(helper.VerificationRequired):
                helper.run_stages(self.phone, self.trace, "all", [], set())

        self.assertEqual(calls, [("browse10", False), ("play20", False), ("listen30", False),
                                 ("watch60", False), ("browse10", True), ("browse10", True)])
        self.assertEqual(self.phone.recover_mgame_main.call_count, 2)
        self.assertFalse(any(call.args[0] == "all_stages_finished" for call in self.trace.record.call_args_list))

    def test_unsettled_deferred_browsing_still_allows_another_deferred_stage_to_finish(self):
        visions = [MagicMock(task=task) for task in helper.TASKS]
        outcomes = [helper.RoundUnsettled("page"), helper.RoundUnsettled("goods"), None,
                    helper.RoundUnsettled("page again"), None]
        with (
            patch.object(helper, "finish_task", side_effect=outcomes) as finish,
            patch.object(helper, "finish_games"),
            patch.object(helper, "finish_browse10"),
        ):
            with self.assertRaisesRegex(helper.RoundUnsettled, helper.TASKS[0].name):
                helper.run_stages(self.phone, self.trace, "all", visions, set())
        self.assertEqual([call.args[1].task.key for call in finish.call_args_list],
                         ["page", "goods", "promo", "page", "goods"])
        self.trace.record.assert_any_call("stage_unsettled", reason="page again", elapsed_seconds=ANY)
        self.assertFalse(any(call.args[0] == "all_stages_finished" for call in self.trace.record.call_args_list))

    def test_browse_verification_is_cleared_only_by_the_same_row_settlement(self):
        for same_row in (False, True):
            with self.subTest(same_row=same_row):
                self.trace.reset_mock()
                self.check_browse_verification_settlement(same_row)

    def test_first_browse_verification_remembers_the_row_for_deferred_scan(self):
        key = MagicMock()
        pending = []
        self.trace.directory = Path("runs")
        with (
            patch.object(helper, "close_share_dialog", return_value=False),
            patch.object(helper, "game60_panel", return_value="list"),
            patch.object(helper, "scan_game60", return_value=("list", (800, "go", None))),
            patch.object(helper, "browse10_key", return_value=key),
            patch.object(helper, "browse10_reward", return_value=2),
            patch.object(helper, "tap_browse10_row"),
            patch.object(helper, "browse10_landing", side_effect=helper.VerificationRequired("manual")),
            patch.object(helper, "save_image"),
        ):
            with self.assertRaises(helper.VerificationRequired):
                helper.finish_browse10(self.phone, self.vision, self.trace, pending_verification=pending)
        self.assertEqual(pending, [key.copy.return_value])

    def check_browse_verification_settlement(self, same_row):
        blocked_key, ready_key = MagicMock(), MagicMock()
        blocked, ready = (800, "go", None), (900, "claim", None)
        self.trace.directory = Path("runs")
        with (
            patch.object(helper, "close_share_dialog", return_value=False),
            patch.object(helper, "game60_panel", return_value="list"),
            patch.object(helper, "scan_game60", side_effect=[("list", blocked), ("list", ready), ("list", None)]) as scan,
            patch.object(helper, "browse10_key", side_effect=[blocked_key, ready_key]),
            patch.object(helper, "matches_browse10", return_value=same_row),
            patch.object(helper, "browse10_reward", return_value=2),
            patch.object(helper, "tap_browse10_row", side_effect=[None, 100]),
            patch.object(helper, "browse10_landing", side_effect=helper.VerificationRequired("manual")),
            patch.object(helper, "confirm_reward_count", return_value=("list", 102)),
            patch.object(helper, "save_image"),
        ):
            if same_row:
                helper.finish_browse10(self.phone, self.vision, self.trace, continue_after_verification=True)
            else:
                with self.assertRaises(helper.VerificationRequired):
                    helper.finish_browse10(self.phone, self.vision, self.trace, continue_after_verification=True)

        self.assertEqual(scan.call_args_list[1].kwargs["exclude_go"], (blocked_key.copy.return_value,))
        if same_row:
            self.trace.record.assert_any_call("timed_no_remaining", rule="browse10", confirmed=1)
        else:
            self.trace.record.assert_any_call("timed_verification_pending", rule="browse10", confirmed=1, pending=1)
            self.assertFalse(any(call.args[0] == "timed_no_remaining" for call in self.trace.record.call_args_list))

    def test_browse_claim_retries_once_if_the_count_has_not_changed(self):
        ready = (900, "claim", None)
        icon = MagicMock()
        with (
            patch.object(helper, "close_share_dialog", return_value=False),
            patch.object(helper, "game60_panel", return_value="list"),
            patch.object(helper, "scan_game60", side_effect=[("list", ready), ("list", None)]),
            patch.object(helper, "browse10_key", return_value=icon),
            patch.object(helper, "browse10_reward", return_value=2),
            patch.object(helper, "tap_browse10_row", return_value=310) as tap,
            patch.object(helper, "confirm_reward_count", side_effect=[
                helper.RewardUnconfirmed(310, 2, 310), ("list", 312),
            ]),
        ):
            helper.finish_browse10(self.phone, self.vision, self.trace)
        self.assertEqual(tap.call_count, 2)
        self.assertEqual(tap.call_args.kwargs, {"expected_count": 310})
        self.trace.record.assert_any_call("timed_claim_retried", rule="browse10", before=310, reward=2)

    def test_browse_claim_does_not_retry_if_latest_capture_already_shows_credit(self):
        icon = object()
        with (
            patch.object(helper, "browse10_rows", return_value=[(900, "claim", (850, 870, 1000, 930))]),
            patch.object(helper, "matches_browse10", return_value=True),
            patch.object(helper, "browse10_reward", return_value=2),
            patch.object(helper, "timed_count", side_effect=[310, 312]),
        ):
            with self.assertRaises(helper.TaskRowMoved):
                helper.tap_browse10_row(self.phone, self.vision, self.trace, icon, "claim", 2, expected_count=310)
        self.phone.tap.assert_not_called()

    def test_pending_browse_row_blocks_go_but_allows_confirmed_claim(self):
        blocked_go, blocked_claim, other_go = (800, "go", None), (800, "claim", None), (900, "go", None)
        with (
            patch.object(helper, "matches_browse10", side_effect=lambda image, y, icon: y == icon),
            patch.object(helper, "browse10_rows", side_effect=[[blocked_go, other_go], [blocked_claim, other_go]]),
        ):
            _, first = helper.scan_game60(self.phone, self.vision, "list", "either", rule="browse10", exclude_go=[800])
            _, second = helper.scan_game60(self.phone, self.vision, "list", "either", rule="browse10", exclude_go=[800])
        self.assertEqual(first, other_go)
        self.assertEqual(second, blocked_claim)

    def test_review_ocr_reuses_only_unchanged_pixels_and_output_mode(self):
        self.trace.directory = Path("runs")
        self.trace.ocr_samples = {}
        image = helper.np.zeros((10, 10), dtype=helper.np.uint8)
        with (
            patch.object(helper, "save_image") as save,
            patch.object(helper, "ocr_backend", side_effect=[b"first", b"changed", b"layout"]) as command,
        ):
            self.assertEqual(helper.read_ocr(self.trace, image, "sample.png", reuse=True), "first")
            self.assertEqual(helper.read_ocr(self.trace, image.copy(), "sample.png", reuse=True), "first")
            image[0, 0] = 1
            self.assertEqual(helper.read_ocr(self.trace, image, "sample.png", reuse=True), "changed")
            self.assertEqual(helper.read_ocr(self.trace, image, "sample.png", reuse=True, layout=True), "layout")
        self.assertEqual(command.call_count, 3)
        save.assert_not_called()
        self.trace.record.assert_called_once_with("ocr_reused", file="sample.png")

    def test_review_exit_ocr_requires_exact_left_button(self):
        self.vision.match.side_effect = lambda image, name, *_: (410, 140, 665, 195) if name == "browse10_review" else None
        image = helper.np.zeros((1480, 740, 3), dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["确认要离开吗？", "确认 离开"]):
            self.assertEqual(helper.browse10_review_exit_button(image, self.vision, self.trace), (190, 1380, 495, 1480))
        with patch.object(helper, "read_ocr", side_effect=["确认要离开吗？", "继续评审"]):
            self.assertIsNone(helper.browse10_review_exit_button(image, self.vision, self.trace))

    def test_review_exit_timeouts_can_recover_without_sending_an_extra_back(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.PROMO_ACTIVITY]
        for button in (None, (190, 1380, 495, 1480)):
            with (
                self.subTest(button=button),
                patch.object(helper, "time", Clock()),
                patch.object(helper, "browse10_review_exit_button", return_value=button),
                patch.object(helper, "is_browse10_review_home", return_value=False),
            ):
                self.phone.reset_mock()
                with self.assertRaises(helper.LandingUnconfirmed):
                    helper.confirm_browse10_review_exit(self.phone, self.vision, self.trace)
                self.assertEqual(self.phone.tap.call_count, int(button is not None))
                self.phone.back.assert_not_called()

    def test_consecutive_webviews_are_closed(self):
        self.phone.frame.side_effect = ["store", "error", "reward"]
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "observe", side_effect=[("unknown", None), ("unknown", None), ("reward", None)]),
            patch.object(helper, "close_ad_webview", return_value=True) as close,
        ):
            result = helper.wait_for_page(self.phone, self.vision, {"reward"}, trace=self.trace, settling=True)
        self.assertEqual(result[1], "reward")
        self.assertEqual(close.call_count, 2)

    def test_app_jump_requires_ten_uninterrupted_foreground_seconds(self):
        clock = Clock()
        package = "com.UCMobile"

        def foreground():
            if self.phone.adb_call.called or 9 <= clock.now < 10:
                return helper.MGAME
            return package

        self.phone.foreground.side_effect = foreground
        with patch.object(helper, "time", clock):
            self.assertTrue(helper.visit_app_jump(self.phone, self.trace, package))

        self.assertGreaterEqual(clock.now, 20)
        self.assertLess(clock.now, 21)
        self.phone.adb_call.assert_called_once_with("shell", "input", "keyevent", "KEYCODE_BACK")
        self.trace.record.assert_any_call("app_jump_visit_elapsed", package=package, seconds=10)
        self.trace.record.assert_any_call("app_jump_returned_by_back", package=package)
        self.phone.return_to_mgame.assert_not_called()

    def test_app_jump_returns_without_counting_an_app_lock(self):
        package = "com.UCMobile"
        self.phone.foreground.return_value = helper.APP_LOCK

        with patch.object(helper, "time", Clock()):
            self.assertFalse(helper.visit_app_jump(self.phone, self.trace, package))

        self.trace.record.assert_called_once_with("app_jump_app_lock", package=package)
        self.phone.adb_call.assert_not_called()
        self.phone.return_to_mgame.assert_called_once()

    def test_app_jump_declines_a_confirmed_prompt_without_counting_the_visit(self):
        self.phone.foreground.return_value = helper.APP_LOCK
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "dismiss_app_start_prompt", return_value=True) as dismiss,
        ):
            self.assertFalse(helper.visit_app_jump(self.phone, self.trace, "com.UCMobile"))
        dismiss.assert_called_once_with(self.phone, self.trace)
        self.trace.record.assert_called_once_with("app_jump_app_lock", package="com.UCMobile")
        self.phone.return_to_mgame.assert_not_called()

    def test_app_jump_starts_counting_after_the_approved_app_opens(self):
        package = "com.UCMobile"
        self.trace.allow_app_launch = True
        self.phone.foreground.side_effect = [
            helper.APP_LOCK, *([package] * 30), helper.MGAME,
        ]
        clock = Clock()

        def confirm_landing(*_args, **_options):
            clock.sleep(5)
            return package

        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "respond_to_app_start_prompt", return_value=package) as approve,
            patch.object(helper, "wait_for_landing_unlock", side_effect=confirm_landing) as landing,
        ):
            self.assertTrue(helper.visit_app_jump(self.phone, self.trace, package))
        approve.assert_called_once_with(self.phone, self.trace, launch_targets={"UC浏览器": package})
        landing.assert_called_once_with(self.phone, self.trace, {package}, 8, announce=False)
        self.assertGreaterEqual(clock.now, 15)
        self.trace.record.assert_any_call("app_jump_visit_elapsed", package=package, seconds=10)

    def test_app_jump_reads_total_from_the_page(self):
        image = helper.np.zeros((125, 280, 3), dtype=helper.np.uint8)
        self.trace.ocr_samples = {}
        with patch.object(helper, "read_ocr", side_effect=["( 0 / 7 )", "(8/8)", "(8/7)", ""]):
            self.assertEqual(helper.app_jump_progress(image, (15, 25, 100, 75), self.trace), (0, 7))
            self.assertEqual(helper.app_jump_progress(image, (15, 25, 100, 75), self.trace), (8, 8))
            with self.assertRaises(helper.CountUnreadable):
                helper.app_jump_progress(image, (15, 25, 100, 75), self.trace)

    def test_app_jump_progress_retries_an_invalid_read_and_reuses_a_valid_one(self):
        self.trace.directory = Path("runs")
        self.trace.ocr_samples = {}
        image = helper.np.zeros((125, 280, 3), dtype=helper.np.uint8)
        title = (15, 25, 100, 75)
        with (
            patch.object(helper, "save_image"),
            patch.object(helper, "ocr_backend", side_effect=[b"8/7", b"8/7", b"2/7", b"3/7"]) as command,
        ):
            with self.assertRaises(helper.CountUnreadable):
                helper.app_jump_progress(image, title, self.trace)
            self.assertEqual(helper.app_jump_progress(image, title, self.trace), (2, 7))
            self.assertEqual(helper.app_jump_progress(image.copy(), title, self.trace), (2, 7))
            image[55, 110] = 255
            self.assertEqual(helper.app_jump_progress(image, title, self.trace), (3, 7))
        self.assertEqual(command.call_count, 4)

    def test_app_jump_finds_the_two_truncated_app_labels(self):
        title = (190, 1530, 570, 1570)
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        layout = json.dumps([
            {"text": "去 百 度 极 速 片", "box": [33, 126, 330, 178]},
            {"text": "跳 转 头 条 极", "box": [31, 2288, 305, 2340]},
            {"text": "百度其他应用", "box": [32, 420, 307, 475]},
        ])
        button = (900, 2200, 1010, 2260)
        self.vision.match.side_effect = [None, button, None, button]
        with patch.object(helper, "read_ocr", return_value=layout):
            result = helper.app_jump_cards(frame, title, self.vision, self.trace)
        self.assertEqual(result, {
            helper.APP_JUMP_TARGETS["百度极速版"]: ("百度极速版", "go", button),
            helper.APP_JUMP_TARGETS["头条极速"]: ("头条极速", "go", button),
        })

    def test_app_jump_waits_for_shuqi_startup_then_counts_ten_seconds(self):
        package = helper.APP_JUMP_TARGETS["书旗小说"]
        loaded = helper.np.full((2400, 1080, 3), 255, dtype=helper.np.uint8)
        black = helper.np.zeros_like(loaded)
        for startup, state, matches in (
            (loaded, "app-jump-startup-ad", [(376, 2095, 705, 2179), None, None]),
            (black, "app-jump-startup-blank", [None, None]),
        ):
            with self.subTest(state=state):
                clock = Clock()
                self.phone.reset_mock()
                self.phone.foreground.side_effect = lambda: helper.MGAME if self.phone.adb_call.called else package
                self.phone.capture.side_effect = [startup, loaded, loaded]
                self.vision.match.side_effect = matches
                with patch.object(helper, "time", clock), patch.object(helper, "Vision", return_value=self.vision):
                    self.assertTrue(helper.visit_app_jump(self.phone, self.trace, package))
                self.assertGreaterEqual(clock.now, 20)
                self.assertLess(clock.now, 22)
                self.trace.record.assert_any_call("app_jump_waiting_for_startup", package=package)
                self.assertIn(state, [call.args[1] for call in self.trace.snapshot.call_args_list])
                self.phone.adb_call.assert_called_once_with("shell", "input", "keyevent", "KEYCODE_BACK")

    def test_app_jump_rechecks_before_stopping_for_a_delayed_claim(self):
        clock = Clock()
        package = "com.baidu.BaiduMap"
        image = object()
        title = (190, 900, 490, 935)
        button = (900, 2200, 1010, 2260)
        go = {package: ("百度地图", "go", button)}
        claim = {package: ("百度地图", "claim", button)}
        self.phone.adb_call.return_value = f"package:{package}\n".encode()

        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "game60_panel", return_value=image),
            patch.object(helper, "find_app_jump_list", return_value=(image, title)),
            patch.object(helper, "app_jump_title", return_value=title),
            patch.object(helper, "app_jump_progress", side_effect=[(6, 7), (6, 7), (6, 7), (7, 7)]),
            patch.object(helper, "app_jump_cards", side_effect=[go, go, go, claim, claim, {}]),
            patch.object(helper, "visit_app_jump", return_value=True) as visit,
        ):
            helper.finish_app_jump(self.phone, self.vision, self.trace, set())

        visit.assert_called_once_with(self.phone, self.trace, package)
        self.assertEqual(self.phone.tap.call_count, 2)
        self.trace.record.assert_any_call("app_jump_settlement_wait", package=package, progress=6)
        self.trace.record.assert_any_call("app_jump_result", package=package, before=6, after=7)
        self.trace.record.assert_any_call("app_jump_progress", completed=7, total=7)

    def test_app_jump_restarts_mgame_once_and_claims_without_revisiting(self):
        package = "com.baidu.BaiduMap"
        image = object()
        title = (190, 900, 490, 935)
        button = (900, 2200, 1010, 2260)
        go = {package: ("百度地图", "go", button)}
        claim = {package: ("百度地图", "claim", button)}
        self.phone.adb_call.return_value = f"package:{package}\n".encode()

        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "Vision", return_value=self.vision),
            patch.object(helper, "game60_panel", return_value=image),
            patch.object(helper, "find_app_jump_list", return_value=(image, title)),
            patch.object(helper, "app_jump_title", return_value=title),
            patch.object(helper, "app_jump_progress", side_effect=[(7, 8)] * 5 + [(8, 8)]),
            patch.object(helper, "app_jump_cards", side_effect=[go, go, go, go, go, claim, claim, {}]),
            patch.object(helper, "visit_app_jump", return_value=True) as visit,
            patch.object(helper, "finish_task") as daily,
        ):
            helper.run_stages(self.phone, self.trace, "appjump", [], set())

        self.phone.restart_mgame.assert_called_once_with(self.vision, self.trace)
        visit.assert_called_once_with(self.phone, self.trace, package)
        self.assertEqual(self.phone.tap.call_count, 2)
        daily.assert_not_called()
        self.trace.record.assert_any_call("app_jump_result", package=package, before=7, after=8)

    def test_app_jump_recaptures_unreadable_progress_before_reading_cards(self):
        image, fresh = object(), object()
        title = (190, 900, 490, 935)
        self.phone.frame.return_value = fresh
        with (
            patch.object(helper, "game60_panel", return_value=image),
            patch.object(helper, "find_app_jump_list", return_value=(image, title)),
            patch.object(helper, "app_jump_title", return_value=title),
            patch.object(helper, "app_jump_progress",
                         side_effect=[helper.CountUnreadable("OCR"), (7, 7)]) as progress,
            patch.object(helper, "app_jump_cards", return_value={}) as cards,
        ):
            helper.finish_app_jump(self.phone, self.vision, self.trace, set())

        self.phone.frame.assert_called_once_with()
        progress.assert_called_with(fresh, title, self.trace, reuse=False)
        cards.assert_called_once_with(fresh, title, self.vision, self.trace)
        self.trace.record.assert_any_call("app_jump_progress_recovered", completed=7, total=7)
        self.phone.tap.assert_not_called()

    def test_app_jump_stops_if_progress_stays_unreadable_after_recapture(self):
        image = object()
        title = (190, 900, 490, 935)
        with (
            patch.object(helper, "game60_panel", return_value=image),
            patch.object(helper, "find_app_jump_list", return_value=(image, title)),
            patch.object(helper, "app_jump_title", return_value=title),
            patch.object(helper, "app_jump_progress", side_effect=helper.CountUnreadable("OCR")) as progress,
            patch.object(helper, "app_jump_cards") as cards,
            self.assertRaises(helper.CountUnreadable),
        ):
            helper.finish_app_jump(self.phone, self.vision, self.trace, set())

        self.phone.frame.assert_called_once_with()
        self.assertEqual(progress.call_count, 2)
        cards.assert_not_called()
        self.phone.tap.assert_not_called()

    def test_app_jump_confirms_a_changed_total_before_tapping_another_card(self):
        package = "com.baidu.BaiduMap"
        image = object()
        fresh = object()
        title = (190, 900, 490, 935)
        button = (900, 2200, 1010, 2260)
        go = {package: ("百度地图", "go", button)}
        claim = {package: ("百度地图", "claim", button)}
        for verified_total in (8, 7, 9):
            with self.subTest(verified_total=verified_total):
                self.phone.reset_mock()
                self.trace.reset_mock()
                self.phone.adb_call.return_value = f"package:{package}\n".encode()
                self.phone.frame.return_value = fresh
                with (
                    patch.object(helper, "time", Clock()),
                    patch.object(helper, "game60_panel", return_value=image),
                    patch.object(helper, "find_app_jump_list", return_value=(image, title)),
                    patch.object(helper, "app_jump_title", return_value=title),
                    patch.object(helper, "app_jump_progress",
                                 side_effect=[(6, 7), (7, 8), (7, verified_total),
                                              (verified_total, verified_total)]) as progress,
                    patch.object(helper, "app_jump_cards", side_effect=[go, go, claim, claim, {}]),
                    patch.object(helper, "visit_app_jump", return_value=True),
                ):
                    if verified_total in {7, 8}:
                        helper.finish_app_jump(self.phone, self.vision, self.trace, set())
                        if verified_total == 8:
                            self.trace.record.assert_any_call("app_jump_total_changed", before=7, after=8, completed=7)
                        else:
                            self.trace.record.assert_any_call("app_jump_total_recaptured", observed=8, confirmed=7, completed=7)
                        self.trace.record.assert_any_call("app_jump_progress", completed=verified_total, total=verified_total)
                        self.assertEqual(self.phone.tap.call_count, 2)
                    else:
                        with self.assertRaises(helper.CountUnreadable):
                            helper.finish_app_jump(self.phone, self.vision, self.trace, set())
                        self.phone.tap.assert_called_once()
                    progress.assert_any_call(fresh, title, self.trace, reuse=False)

    def test_app_jump_recaptures_a_missing_card_button_before_tapping(self):
        package = "com.baidu.searchbox.lite"
        title = (190, 900, 490, 935)
        initial, fresh = object(), object()
        old_claim = {package: ("百度极速版", "claim", (900, 2160, 1010, 2220))}
        claim = {package: ("百度极速版", "claim", (900, 2200, 1010, 2260))}
        go = {package: ("百度极速版", "go", (900, 2200, 1010, 2260))}
        for second_read in (claim, go):
            with self.subTest(second_read=second_read):
                self.phone.reset_mock()
                self.trace.reset_mock()
                self.phone.frame.side_effect = [initial, fresh]
                with (
                    patch.object(helper, "time", Clock()),
                    patch.object(helper, "game60_panel", return_value=initial),
                    patch.object(helper, "find_app_jump_list", return_value=(initial, title)),
                    patch.object(helper, "app_jump_title", return_value=title),
                    patch.object(helper, "app_jump_progress", return_value=(7, 7)),
                    patch.object(helper, "app_jump_cards", side_effect=[old_claim, {}, second_read, {}]) as cards,
                ):
                    if second_read == claim:
                        helper.finish_app_jump(self.phone, self.vision, self.trace, set())
                        self.phone.tap.assert_called_once_with((955, 2230))
                    else:
                        with self.assertRaises(helper.LandingUnconfirmed):
                            helper.finish_app_jump(self.phone, self.vision, self.trace, set())
                        self.phone.tap.assert_not_called()
                cards.assert_any_call(fresh, title, self.vision, self.trace, reuse=False)

    def test_app_jump_claims_a_visible_reward_even_when_the_progress_is_full(self):
        package = "com.baidu.searchbox.lite"
        title = (190, 900, 490, 935)
        button = (900, 2200, 1010, 2260)
        claim = {package: ("百度极速版", "claim", button)}
        image = object()
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "game60_panel", return_value=image),
            patch.object(helper, "find_app_jump_list", return_value=(image, title)),
            patch.object(helper, "app_jump_title", return_value=title),
            patch.object(helper, "app_jump_progress", return_value=(7, 7)),
            patch.object(helper, "app_jump_cards", side_effect=[claim, claim, {}]),
            patch.object(helper, "visit_app_jump") as visit,
        ):
            helper.finish_app_jump(self.phone, self.vision, self.trace, set())
        self.phone.tap.assert_called_once_with(helper.center(button))
        visit.assert_not_called()
        self.trace.record.assert_any_call("app_jump_result", package=package, before=7, after=7)

    def test_app_jump_does_not_restart_mgame_a_second_time(self):
        attempted_snapshots = []

        def unresolved(_phone, _vision, _trace, attempted):
            attempted_snapshots.append(attempted.copy())
            attempted.update({("com.UCMobile", "go"), ("cn.missevan", "claim")})
            raise helper.RoundUnsettled("pending")

        with patch.object(helper, "finish_app_jump", side_effect=unresolved) as finish:
            with self.assertRaises(helper.RoundUnsettled):
                helper.run_stages(self.phone, self.trace, "appjump", [], set())

        self.phone.restart_mgame.assert_called_once()
        self.assertEqual(finish.call_count, 2)
        self.assertEqual(attempted_snapshots, [set(), {("cn.missevan", "claim")}])
        self.trace.record.assert_any_call("app_jump_visit_retry_enabled", packages=["com.UCMobile"])

    def test_webview_closure_has_a_limit(self):
        self.phone.frame.return_value = "unknown"
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "observe", return_value=("unknown", None)),
            patch.object(helper, "close_ad_webview", return_value=True) as close,
        ):
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.wait_for_page(self.phone, self.vision, {"reward"}, timeout=1, trace=self.trace, settling=True)
        self.assertEqual(close.call_count, 3)

    def test_blank_ad_webview_requires_a_close_match_and_stable_activity(self):
        frame = helper.np.full((2400, 1080, 3), 255, dtype=helper.np.uint8)
        component = [helper.MGAME, helper.AD_WEBVIEW]
        self.phone.foreground_component.return_value = component
        self.vision.match.side_effect = [None] * 9 + [(181, 150, 229, 194)]
        self.assertFalse(helper.close_ad_webview(self.phone, self.vision, frame, self.trace))
        self.phone.tap.assert_not_called()
        self.assertTrue(helper.close_ad_webview(self.phone, self.vision, frame, self.trace))
        self.phone.tap.assert_called_once_with((205, 172))
        self.trace.record.assert_called_once_with("ad_webview_closed", state="ad-web-blank", point=(205, 172))

    def test_qqlive_ad_webview_requires_branding_and_the_close_control(self):
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        component = [helper.MGAME, helper.AD_WEBVIEW]
        self.phone.foreground_component.return_value = component
        close = (182, 149, 230, 196)
        self.vision.match.side_effect = [None] * 6 + [(47, 292, 288, 345), close]
        self.assertFalse(helper.close_ad_webview(self.phone, self.vision, frame, self.trace))
        self.phone.tap.assert_not_called()
        self.assertTrue(helper.close_ad_webview(self.phone, self.vision, frame, self.trace))
        self.phone.tap.assert_called_once_with(helper.center(close))
        self.trace.record.assert_called_once_with("ad_webview_closed", state="ad-web-qqlive", point=helper.center(close))

    def test_goods_store_is_timed_in_app_and_rechecked_before_closing(self):
        self.vision.task = helper.TASKS[1]
        self.vision.match.return_value = None
        component = [helper.MGAME, helper.AD_WEBVIEW]
        self.phone.foreground_component.return_value = component
        initial, fresh = object(), object()
        self.phone.frame.side_effect = [initial, fresh]
        clock = Clock()

        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "is_ad_web_store", return_value=True) as store,
            patch.object(helper, "close_ad_webview", return_value=True) as close,
        ):
            self.assertFalse(helper.browse_external(self.phone, self.vision, self.trace))

        self.assertEqual(clock.now, 7)
        self.assertEqual([call.args[0] for call in store.call_args_list], [initial, fresh])
        close.assert_called_once_with(self.phone, self.vision, fresh, self.trace)
        self.phone.return_to_mgame.assert_not_called()

    def test_goods_mangotv_ad_times_the_page_and_uses_only_the_close_control(self):
        self.vision.task = helper.TASKS[1]
        self.phone.foreground_component.return_value = [helper.MGAME, helper.AD_WEBVIEW]
        frame = object()
        self.phone.frame.return_value = frame
        close = (182, 149, 230, 196)
        controls = {"ad_web_mangotv": (178, 634, 890, 846), "ad_web_close": close}
        self.vision.match.side_effect = lambda _image, name, *_args: controls.get(name)
        clock = Clock()
        with patch.object(helper, "time", clock):
            self.assertFalse(helper.browse_external(self.phone, self.vision, self.trace))
        self.assertEqual(clock.now, 7)
        self.phone.tap.assert_called_once_with(helper.center(close))
        self.phone.return_to_mgame.assert_not_called()
        self.trace.record.assert_any_call("ad_webview_closed", state="ad-web-mangotv", point=helper.center(close))

    def test_goods_store_leaves_no_close_click_when_timing_is_interrupted(self):
        self.phone.foreground_component.return_value = [helper.MGAME, "another.Activity"]
        with patch.object(helper, "time", Clock()), patch.object(helper, "close_ad_webview") as close:
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.browse_goods_ad_webview(self.phone, self.vision, self.trace, object(), 5)
        close.assert_not_called()

    def test_settlement_returns_once_from_the_market_ad_card(self):
        self.phone.frame.side_effect = [helper.ForegroundChanged(), helper.ForegroundChanged(), "reward"]
        self.phone.foreground.return_value = helper.MARKET_AD_CARD[0]
        self.phone.foreground_component.return_value = helper.MARKET_AD_CARD
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "observe", return_value=("reward", None)),
        ):
            _, state, _ = helper.wait_for_page(self.phone, self.vision, {"reward"}, trace=self.trace, settling=True)
        self.assertEqual(state, "reward")
        self.phone.return_to_mgame.assert_called_once_with()
        self.phone.tap.assert_not_called()

    def test_orange_promo_rank_requires_sales_title_and_trend_tab(self):
        image = helper.np.full((2400, 1080, 3), (40, 145, 250), dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["儿童乐园 销 量 榜", "趋 势 榜"]) as ocr:
            self.assertTrue(helper.is_ranked_promo(image, self.trace))
        self.assertEqual([call.args[2] for call in ocr.call_args_list], [
            "promo-sales-rank-title.png", "promo-sales-rank-tab.png",
        ])
        with patch.object(helper, "read_ocr", side_effect=["儿童乐园销量榜", "更多优惠"]):
            self.assertFalse(helper.is_ranked_promo(image, self.trace))

    def test_lowprice_promo_accepts_the_game_container_and_rechecks_the_title(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.GAME_ACTIVITY]
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "observe", return_value=("unknown", None)),
            patch.object(helper, "is_lowprice_promo", side_effect=[True, False]),
        ):
            _, state, _ = helper.wait_for_page(self.phone, self.vision, {"promo_landing"}, trace=self.trace)
            self.assertEqual(state, "promo_lowprice")
            with self.assertRaisesRegex(helper.LandingUnconfirmed, "无法确认低价好物页"):
                helper.browse_promo_page(self.phone, self.vision, self.trace, page=state, seconds=5)
        self.assertGreaterEqual(clock.now, 7)
        self.phone.back.assert_not_called()

    def test_promo_verification_closes_only_the_confirmed_exit(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.VERIFICATION_ACTIVITY]
        self.vision.match.side_effect = lambda _, name, *_args: (
            (944, 677, 1006, 735) if name == "elephant_verification_close" else None
        )
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "observe", return_value=("unknown", None)),
        ):
            with self.assertRaisesRegex(helper.LandingUnconfirmed, "已关闭"):
                helper.wait_for_page(self.phone, self.vision, {"promo_landing"}, trace=self.trace)
        self.trace.record.assert_called_once_with(
            "verification_dismissed", activity=helper.VERIFICATION_ACTIVITY, point=(975, 706),
        )
        self.phone.tap.assert_called_once_with((975, 706))
        self.assertEqual(clock.waits, [])

    def test_promo_activity_restriction_is_reported_without_waiting_or_clicking(self):
        component = [helper.MGAME, helper.GAME_ACTIVITY]
        self.phone.foreground_component.return_value = component
        self.vision.match.side_effect = lambda _, name, *_args: (
            (182, 511, 901, 635) if name == "promo_activity_restricted" else None
        )
        clock = Clock()
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "observe", return_value=("unknown", None)),
        ):
            with self.assertRaisesRegex(helper.LandingUnconfirmed, "暂不支持参与此活动"):
                helper.wait_for_page(self.phone, self.vision, {"ad", "promo_landing"}, timeout=18, trace=self.trace)
        self.trace.snapshot.assert_called_once_with(
            self.phone, "promo-activity-restricted", image=self.phone.frame.return_value, component=component,
        )
        self.phone.tap.assert_not_called()
        self.assertEqual(clock.waits, [])

    def test_purple_sales_rank_rechecks_the_title_in_a_tighter_crop(self):
        image = helper.np.full((2400, 1080, 3), (170, 40, 185), dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["休闲玩乐 诮量榜", "休闲玩乐 销 量 榜"]) as ocr:
            self.assertTrue(helper.is_ranked_promo(image, self.trace))
        self.assertEqual(ocr.call_args.args[2], "promo-purple-rank-title.png")

    def test_dark_store_banner_leaves_the_lower_navigation_available(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        image[1935:2035, 24:700] = 255
        with patch.object(helper, "read_ocr", return_value="团购 技师 评价 更多推荐") as ocr:
            self.assertTrue(helper.is_store_detail(image, self.trace, lower_tabs=True))
            self.assertFalse(helper.is_store_detail(image, self.trace))
        self.assertEqual(ocr.call_args.args[1].shape, (100, 676, 3))

    def test_promo_store_tab_recognition_requires_the_observed_labels(self):
        image = helper.np.full((2400, 1080, 3), 255, dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", return_value="团购 技师 评价 更多推荐") as ocr:
            self.assertTrue(helper.is_store_detail(image, self.trace, lower_tabs=True))
        self.assertEqual(ocr.call_args.args[2], "promo-store-tabs.png")
        with patch.object(helper, "read_ocr", return_value="团购 评价 推荐"):
            self.assertFalse(helper.is_store_detail(image, self.trace, lower_tabs=True))

    def test_promo_store_return_rechecks_the_layout_after_its_timer(self):
        clock = Clock()
        self.phone.foreground_component.return_value = [helper.MGAME, helper.MRN_BASE_ACTIVITY]
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "observe", return_value=("unknown", None)),
            patch.object(helper, "is_store_detail", side_effect=[True, False]) as detail,
        ):
            _, page, _ = helper.wait_for_page(self.phone, self.vision, {"promo_landing"}, trace=self.trace)
            self.assertEqual(page, "promo_store")
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.browse_promo_page(self.phone, self.vision, self.trace, page=page, seconds=5)
        self.assertEqual(detail.call_count, 2)
        self.assertGreaterEqual(clock.now, 7)
        self.phone.back.assert_not_called()


    def test_novel_library_alternate_heading_uses_the_verified_pause_and_back(self):
        self.phone.foreground_component.return_value = [helper.MGAME, helper.NOVEL_LIBRARY]
        self.vision.match.side_effect = [None, (91, 131, 315, 199), (627, 2111, 688, 2186)]
        with patch.object(helper, "time", Clock()):
            helper.leave_novel_audio(self.phone, self.vision)
        self.phone.tap.assert_called_once_with((657, 2148))
        self.phone.back.assert_called_once_with()


    def test_reward_count_rechecks_a_number_missing_digits(self):
        image = object()
        capture = MagicMock(return_value=image)
        with patch.object(helper, "timed_count", side_effect=[4, 294]) as count:
            self.assertEqual(helper.confirm_reward_count(capture, self.trace, "listen", 292, 2, 10), (image, 294))
        capture.assert_called_once()
        self.assertTrue(count.call_args.kwargs["alternate"])

    def test_count_digit_matching_keeps_the_leading_digits(self):
        atlas = helper.load_templates()["count-digits"]
        frame = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        self.assertIsNone(helper.recognize_timed_count(frame))
        glyphs = [atlas[:, digit * 28:(digit + 1) * 28] for digit in (3, 1, 4)]
        with patch.object(helper, "count_digit_shapes", return_value=glyphs):
            self.assertEqual(helper.timed_count(frame, self.trace, "three-digits"), 314)
        self.trace.record.assert_called_once_with("reward_count_digits_matched", tag="three-digits", value=314)

    def test_late_qqlive_return_button_recovers_reward_wait(self):
        self.phone.frame.side_effect = [helper.ForegroundChanged(), helper.ForegroundChanged(), "reward"]
        self.phone.foreground.return_value = "com.tencent.qqlive"
        with (
            patch.object(helper, "time", Clock()),
            patch.object(helper, "observe", return_value=("reward", None)),
            patch.object(helper, "tap_qqlive_return", side_effect=[False, True]) as tap,
        ):
            _, state, _ = helper.wait_for_page(self.phone, self.vision, {"reward"}, trace=self.trace, settling=True)
        self.assertEqual(state, "reward")
        self.assertEqual(tap.call_count, 2)

    def test_qqlive_return_rechecks_the_activity_before_tapping(self):
        package = "com.tencent.qqlive"
        self.phone.foreground_component.side_effect = [[package, "previous"], [package, "next"]]
        self.vision.match.return_value = (10, 20, 30, 40)
        self.assertFalse(helper.tap_qqlive_return(self.phone, self.vision, self.trace))
        self.phone.adb_call.assert_not_called()

    def test_visible_entry_failure_ends_wait_after_a_short_grace_period(self):
        clock = Clock()
        self.vision.match.return_value = (1, 1, 2, 2)
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "observe", return_value=("task", None)),
        ):
            with self.assertRaisesRegex(helper.LandingUnconfirmed, "操作失败"):
                helper.wait_for_page(self.phone, self.vision, {"ad"}, timeout=18)
        self.assertGreaterEqual(clock.now, 3)
        self.assertLess(clock.now, 4)
        self.vision.match.assert_called_once()

    def test_browse10_ignores_the_repeating_promotion_row(self):
        def match(image, name, region):
            if name == helper.TASKS[2].title and region[1] == 916:
                return (180, 920, 450, 975)
            if name == "go":
                return (900, region[1], 980, region[3])

        self.vision.match.side_effect = match
        with patch.object(helper, "rule_positions", return_value=[1000, 1200]):
            rows = list(helper.browse10_rows(self.vision, object()))
        self.assertEqual([row[0] for row in rows], [1200])

    def test_opening_timed_task_list_handles_an_existing_reward(self):
        image = object()
        with (
            patch.object(helper, "wait_for_page", side_effect=[(object(), "coins", None), (object(), "reward", None)]) as wait,
            patch.object(helper, "tap_verified") as tap,
            patch.object(helper, "dismiss_reward", return_value=("reward", (image, "list", None))) as dismiss,
        ):
            result = helper.game60_panel(self.phone, self.vision, self.trace)
        self.assertIs(result, image)
        tap.assert_called_once_with(
            self.phone, self.vision, self.trace, "coins",
            next_states={"list", "task", "task_unavailable", "reward", "reward_final"},
        )
        dismiss.assert_called_once()
        self.assertIn("reward", wait.call_args.args[2])

    def test_coin_entry_rechecks_a_transition_instead_of_stopping_or_tapping_twice(self):
        destination = object()
        with (
            patch.object(helper, "observe", return_value=("unknown", None)),
            patch.object(helper, "wait_for_page", return_value=(destination, "list", None)) as wait,
        ):
            settled = helper.tap_verified(self.phone, self.vision, self.trace, "coins", next_states={"list"})
        self.assertIs(settled, destination)
        wait.assert_called_once_with(self.phone, self.vision, {"coins", "list"}, timeout=3)
        self.phone.tap.assert_not_called()
        self.trace.record.assert_called_once_with("entry_already_open", expected="coins", state="list")

    def test_fullscreen_ad_button_requires_both_instruction_and_label(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["浏览 6 秒领取奖励", "立即前往"]):
            button = helper.promo_fullscreen_button(image, helper.PROMO_SIGMOB_AD, self.trace)
        self.assertEqual(helper.center(button), (530, 1524))
        with patch.object(helper, "read_ocr", side_effect=["浏览 6 秒领取奖励", "立即安装"]):
            self.assertIsNone(helper.promo_fullscreen_button(image, helper.PROMO_SIGMOB_AD, self.trace))

    def test_douyin_portrait_variant_uses_the_verified_open_button(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        labels = ["开 App 体验 15 秒", "", "抖 音", "点击打开或下载第三方应用"]
        with patch.object(helper, "read_ocr", side_effect=labels):
            button = helper.promo_fullscreen_button(image, helper.PROMO_PORTRAIT_AD, self.trace)
        self.assertEqual(button, helper.DOUYIN_OPEN_BUTTON)

    def test_video_end_card_uses_the_central_launch_button(self):
        image = helper.np.zeros((2400, 1080, 3), dtype=helper.np.uint8)
        with patch.object(helper, "read_ocr", side_effect=["", "百度地图\n启动\n重新播放"]):
            button = helper.promo_fullscreen_button(image, helper.PROMO_VIDEO_AD, self.trace)
        self.assertEqual(button, helper.PROMO_VIDEO_END_BUTTON)

    def test_game_screenshot_time_counts_toward_wait(self):
        clock = Clock()
        self.phone.foreground_component.return_value = [helper.MGAME, helper.GAME_ACTIVITY]
        self.phone.home.return_value = "launcher"
        self.phone.foreground.return_value = "launcher"
        self.trace.snapshot.side_effect = lambda *args, **kwargs: setattr(clock, "now", clock.now + 3)
        with patch.object(helper, "time", clock), patch.object(helper, "return_game60_panel"):
            helper.play_game60(self.phone, self.vision, self.trace, seconds=62)
        self.assertEqual(clock.waits, [59])
        self.phone.return_to_mgame.assert_called_once()

    def test_game_foreground_retry_does_not_count_interruption(self):
        game = [helper.MGAME, helper.GAME_ACTIVITY]
        ad = [helper.MGAME, helper.GAME_AD]
        self.phone.foreground_component.side_effect = [game, game, ad]
        with patch.object(helper, "time", Clock()), patch.object(helper, "return_game60_panel") as close:
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.play_game60(self.phone, self.vision, self.trace, seconds=70, foreground=True)
        self.phone.home.assert_not_called()
        close.assert_not_called()
        self.assertFalse(any(call.args[0] == "game60_timer_elapsed" for call in self.trace.record.call_args_list))

    def test_media_screenshot_time_counts_toward_wait(self):
        clock = Clock()
        self.phone.foreground_component.return_value = [helper.MGAME, helper.TIMED_PLAYERS["listen30"][0]]
        self.trace.snapshot.side_effect = lambda *args, **kwargs: setattr(clock, "now", clock.now + 3)
        with (
            patch.object(helper, "time", clock),
            patch.object(helper, "start_novel_audio"),
            patch.object(helper, "leave_novel_audio"),
            patch.object(helper, "leave_drama"),
            patch.object(helper, "game60_panel"),
        ):
            helper.timed_media(self.phone, self.vision, self.trace, "listen30")
        self.assertEqual(clock.now, 32)
        self.assertTrue(any(call.args[0] == "timed_media_completed" for call in self.trace.record.call_args_list))

    def test_media_interruption_cannot_report_completion(self):
        clock = Clock()
        self.phone.foreground_component.side_effect = [[helper.MGAME, helper.TIMED_PLAYERS["watch60"][0]], [helper.MGAME, "changed"]]
        # Even if saving a screenshot takes the whole wait, verify the final component.
        self.trace.snapshot.side_effect = lambda *args, **kwargs: setattr(clock, "now", 63)
        with patch.object(helper, "time", clock):
            with self.assertRaises(helper.LandingUnconfirmed):
                helper.timed_media(self.phone, self.vision, self.trace, "watch60")
        self.trace.record.assert_any_call("timed_media_interrupted", rule="watch60", component=[helper.MGAME, "changed"])
        self.assertFalse(any(call.args[0] == "timed_media_completed" for call in self.trace.record.call_args_list))
        self.phone.back.assert_not_called()


if __name__ == "__main__":
    unittest.main()

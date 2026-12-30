# Adapted from Mgame-auto-count-tasks at 47cebcdde1a4fbea839df80cb5a4ae8a1adac522
from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache, partial
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "templates"
USB_RECONNECT_SECONDS = 480
MGAME = "com.sankuai.meituan"
MGAME_MAIN = MGAME + "/com.meituan.android.pt.homepage.activity.MainActivity"
APP_LOCK = "com.miui.securitycenter"
APP_START_PROMPT = [APP_LOCK, "com.miui.wakepath.ui.ConfirmStartActivity"]
PROMO_ACTIVITY = "com.meituan.android.knb.core.StandardKnbActivity"
MRN_BASE_ACTIVITY = "com.meituan.android.mrn.container.MRNBaseActivity"
MSC_ACTIVITY = "com.meituan.msc.modules.container.MSCActivity"
MONTH_PAY_ACTIVITY = "com.sankuai.eh.framework.EHContainerActivity"
PROMO_SEARCH = MGAME + ".search.result.SearchResultActivity"
PROMO_WEBVIEW = "com.sankuai.titans.adapter.mtapp.KNBWebViewActivity"
VERIFICATION_ACTIVITY = "com.meituan.android.yoda.activity.YodaRouterTransparentActivity"
BROWSE_VERIFICATION_ACTIVITIES = {
    VERIFICATION_ACTIVITY, "com.meituan.android.yoda.activity.YodaConfirmActivity",
}
PROMO_LIVE = "com.dianping.live.live.mrn.MLiveMRNActivity"
PROMO_GROUP = "com.meituan.android.mtgb.business.main.MTGMainActivity"
PROMO_ATTRACTION = "com.meituan.traveltools.mrncontainer.HTMRNBaseActivity"
AD_WEBVIEW = "com.ubix.ssp.open.comm.UBiXWebViewActivity"
MARKET_AD_CARD = ["com.xiaomi.market", "com.xiaomi.market.ui.detail.AppDetailCardActivity"]
PROMO_PORTRAIT_AD = "com.qq.e.ads.PortraitADActivity"
PROMO_VIDEO_AD = MGAME + ".msv.page.activity.MSVPageActivity"
PROMO_SIGMOB_AD = "com.sigmob.sdk.base.common.PortraitAdActivity"
DOUYIN_PACKAGE = "com.ss.android.ugc.aweme"
DOUYIN_OPEN_BUTTON = (215, 2120, 870, 2230)
PROMO_VIDEO_END_BUTTON = (433, 1325, 647, 1434)
PROMO_EXTERNAL_APPS = {"com.dianping.v1"}
WECHAT_AD = ["com.tencent.mm", "com.tencent.mm.plugin.sns.ad.landingpage.ui.activity.DynamicCanvasPageUI"]
BROWSE_NOVEL_AD = ["com.dragon.read", "com.dragon.read.pages.main.MainFragmentActivity"]
GOODS_EXTERNAL_APPS = {
    "com.qiyi.video", "com.UCMobile", "com.tencent.qqlive", DOUYIN_PACKAGE,
    "com.ss.android.article.lite", "cn.missevan", "com.sina.weibo",
    "com.quark.browser", "com.taobao.idlefish", "com.phoenix.read",
}
GAME_ACTIVITY = "com.meituan.android.mgc.container.MGCGameActivity"
GAME_AD = "com.windmill.sdk.widget.InterstitialView_4012001"
GAME_AD_COMPACT = "com.windmill.sdk.widget.InterstitialView_4012003"
GAME60_AD_COMPONENTS = ([MGAME, GAME_AD], [MGAME, GAME_AD_COMPACT])
GAME_COMPONENTS = ([MGAME, GAME_ACTIVITY], *GAME60_AD_COMPONENTS)
GAME_WAIT_SECONDS = 62
GAME_FOREGROUND_RETRY_SECONDS = GAME_WAIT_SECONDS + 8
APP_JUMP_WAIT_SECONDS = 10
APP_JUMP_TARGETS = {
    "百度极速版": "com.baidu.searchbox.lite",
    "QQ音乐": "com.tencent.qqmusic",
    "UC浏览器": "com.UCMobile",
    "芒果TV": "com.hunantv.imgo.activity",
    "猫耳FM": "cn.missevan",
    "书旗小说": "com.shuqi.controller",
    "头条极速": "com.ss.android.article.lite",
    "百度地图": "com.baidu.BaiduMap",
}
LANDING_APPS = {
    "com.android.browser", "com.alibaba.wireless", "com.kuaishou.nebula",
    "com.tmall.wireless", "com.taobao.taobao", "com.baidu.netdisk",
    "com.aliyun.tongyi", "com.baidu.BaiduMap", "com.jingdong.app.mall",
}
BROWSE_APP_LAUNCH_TARGETS = {
    "阿里巴巴": "com.alibaba.wireless",
    "番茄免费小说": "com.dragon.read",
    "百度地图": "com.baidu.BaiduMap",
    "快手极速版": "com.kuaishou.nebula",
}
APP_START_NAME_TEMPLATES = {
    "百度极速版": ("app_start_baidu_lite", (395, 1880, 748, 2080), 0.94),
    "芒果TV": ("app_start_mangotv", (440, 1910, 690, 2090), 0.91),
}
SIZE = (1080, 2400)
CHANCES = (62, 396, 148, 458)
PROFILE_COINS_REGION = (850, 735, 1055, 1180)
GAME_CENTER_LABELS = ("玩游戏", "最近在玩", "好游推荐")


@dataclass(frozen=True)
class Task:
    key: str
    name: str
    seconds: int
    reward: int
    title: str
    row_reward: str
    cta: str | None
    badge: str


TASKS = (
    Task("page", "浏览页面领奖励", 3, 2, "task", "task_reward", "browse_cta", "reward_two"),
    Task("goods", "浏览好物5秒", 5, 3, "good_task", "good_task_reward", "good_cta", "reward_three"),
    Task("promo", "浏览优惠活动", 10, 3, "promo_task", "promo_task_reward", None, "reward_three"),
)


class Stop(RuntimeError):
    pass


class RoundUnsettled(Stop):
    pass


class VerificationRequired(Stop):
    pass


class ForegroundChanged(Stop):
    pass


class CaptureUnavailable(Stop):
    pass


class LandingUnconfirmed(Stop):
    pass


class TaskRowMoved(Stop):
    pass


class CountUnreadable(Stop):
    pass


class RewardUnconfirmed(Stop):
    def __init__(self, before, reward, observed):
        self.observed = observed
        last = observed if observed is not None else "无法识别"
        super().__init__(f"未确认领奖 +{reward}，原次数 {before}，最后读数 {last}。")


class DeviceDisconnected(Stop):
    pass






def decode(data):
    if not data:
        raise CaptureUnavailable("截图暂不可用，手机可能正在切换页面。")
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise CaptureUnavailable("截图不完整或无法解码。")
    return image


def load_image(path):
    return decode(path.read_bytes())


def save_image(path, image):
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise Stop("无法写入诊断截图。")
    path.write_bytes(data.tobytes())




def check_size(image):
    if image.shape[1::-1] != SIZE:
        raise Stop(f"截图尺寸必须为 {SIZE[0]}×{SIZE[1]} 竖屏。")


def crop(image, box):
    left, top, right, bottom = box
    return image[top:bottom, left:right]


@lru_cache(maxsize=1)
def load_templates():
    return {
        path.stem: cv2.cvtColor(load_image(path), cv2.COLOR_BGR2GRAY)
        for path in ASSETS.glob("*.png")
    }


class Vision:
    def __init__(self, task=TASKS[0]):
        self.task = task
        self.templates = load_templates()

    def match(self, image, name, region, minimum=0.90, competing=None, *, white_mask=False):
        template = self.templates[name]
        view = cv2.cvtColor(crop(image, region), cv2.COLOR_BGR2GRAY)
        if white_mask:
            # Isolate white controls from a changing video background.
            _, view = cv2.threshold(view, 220, 255, cv2.THRESH_BINARY)
            _, template = cv2.threshold(template, 220, 255, cv2.THRESH_BINARY)
        height, width = template.shape
        if height > view.shape[0] or width > view.shape[1]:
            return None
        scores = cv2.matchTemplate(view, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < minimum:
            return None
        if competing:
            other = self.templates[competing]
            if white_mask:
                _, other = cv2.threshold(other, 220, 255, cv2.THRESH_BINARY)
            other_score = cv2.minMaxLoc(cv2.matchTemplate(view, other, cv2.TM_CCOEFF_NORMED))[1]
            if score < other_score + 0.015:
                return None
        scores[max(0, y - height // 2):y + height // 2 + 1,
               max(0, x - width // 2):x + width // 2 + 1] = -1
        if cv2.minMaxLoc(scores)[1] >= score - 0.04:
            return None
        left, top = x + region[0], y + region[1]
        return (left, top, left + width, top + height)

    def task_title(self, image):
        return self.match(image, self.task.title, (175, 705, 565, 2300))

    def promo_five_second_reward(self, image, title_y):
        return self.match(image, "good_task_reward", (180, title_y + 38, 575, title_y + 136))

    def task_wait_seconds(self, image):
        if self.task.key == "promo":
            title = self.task_title(image)
            if title and self.promo_five_second_reward(image, title[1]):
                return 5
        return self.task.seconds

    def promo_button(self, image, trace):
        # Require the observed ad dialog layout, then read its instruction.
        close = self.match(image, "ad_close", (479, 1675, 603, 1890))
        if close is None:
            return None
        y = center(close)[1] - 256
        region = (155, y - 48, 925, y + 48)
        pixels = crop(image, region)
        yellow = (pixels[:, :, 2] > 200) & (pixels[:, :, 1] > 165) & (pixels[:, :, 0] < 130)
        if float(np.mean(yellow)) < 0.70:
            return None
        text = read_ocr(trace, pixels, "promo-ad-button.png", reuse=True)
        if not re.fullmatch(r"点击并浏览(?:5|10)秒领奖励", re.sub(r"\s+", "", text)):
            return None
        return region

    def identify(self, image):
        check_size(image)
        other = TASKS[1] if self.task == TASKS[0] else TASKS[0]
        if self.match(image, "reward_title", (275, 665, 802, 880), 0.86):
            if self.match(image, self.task.badge, (672, 900, 850, 1055), 0.89, competing=other.badge):
                if self.match(image, "reward_final", (390, 1525, 690, 1670)):
                    return "reward_final", None
                return "reward", None
            return "unknown", None
        target = self.match(image, self.task.cta, (245, 1390, 831, 1640), competing=other.cta) if self.task.cta else None
        if target and self.bright(crop(image, target), 185):
            return "ad", target
        if self.task.key == "promo" and (
            self.match(image, "promo_member", (80, 130, 390, 248))
            or self.match(image, "promo_weekly", (270, 128, 815, 248))
            or self.match(image, "promo_hotel", (270, 128, 815, 248))
            or self.match(image, "promo_group", (84, 105, 286, 204))
            or self.match(image, "promo_takeout", (143, 117, 397, 215))
        ):
            return "promo_landing", None
        if self.match(image, "panel", (270, 555, 800, 688)) and self.bright(image[565:585, 180:260], 225):
            title = self.task_title(image)
            if title:
                y = title[1]
                if y + 136 > 2350:
                    return "list", None
                reward = self.match(image, self.task.row_reward, (180, y + 38, 575, y + 136))
                if reward is None and self.task.key == "promo":
                    reward = self.promo_five_second_reward(image, y) or self.match(
                        image, "promo_click_reward", (180, y + 38, 650, y + 136)
                    )
                button = self.match(image, "go", (850, max(700, y - 12), 1030, y + 99))
                if reward and button:
                    return "task", button
                return "task_unavailable", None
            return "list", None
        if self.match(image, "coins_title", (65, 120, 260, 215)):
            target = self.match(image, "add_chances", (38, 735, 218, 872))
            return ("coins", target) if target and self.bright(crop(image, target), 185) else ("unknown", None)
        if self.match(image, "profile_tab", (900, 2250, 1045, 2350)):
            target = (self.match(image, "coins_entry", PROFILE_COINS_REGION)
                      or self.match(image, "coins_entry_compact", PROFILE_COINS_REGION, 0.89))
            if target:
                return "profile", target
        return "unknown", None

    @staticmethod
    def bright(image, level):
        return float(np.median(image.max(axis=2))) >= level


def center(box):
    return ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)


def read_ocr(trace, image, filename, *, layout=False, reuse=False):
    path = trace.directory / filename
    if reuse:
        previous = trace.ocr_samples.get(filename)
        if previous is not None and previous[0] == layout and np.array_equal(previous[1], image):
            trace.record("ocr_reused", file=filename)
            return previous[2]
    trace.ocr_samples.pop(filename, None)
    result = ocr_backend(trace, image, filename, layout).decode("utf-8").strip()
    if reuse:
        trace.ocr_samples[filename] = (layout, image.copy(), result)
    return result


def read_progress_values(trace, image, filename, *, reuse=False):
    output = read_ocr(trace, image, filename, reuse=reuse)
    values = re.findall(r"(?<!\d)(\d{1,2})\s*[/／]\s*(\d{1,2})(?!\d)", output)
    progress = [(int(done), int(total)) for done, total in values]
    return [(done, total) for done, total in progress if 0 <= done <= total <= 30 and total > 0]


def read_progress(image, vision, trace, label):
    title = vision.task_title(image)
    if title is None:
        raise Stop("画面中找不到任务名称。")
    left, top, right, bottom = title
    inset = 17 if vision.task.key == "promo" else 8
    snippet = crop(image, (right + inset, top - 4, min(right + 175, 820), bottom + 4))
    previous = trace.last_progress
    if previous is not None:
        task, pixels, done, total, source = previous
        if task == vision.task.key and np.array_equal(pixels, snippet):
            trace.record("progress", completed=done, total=total, ocr_reused_from=source)
            return done, total
    original_gray = cv2.cvtColor(snippet, cv2.COLOR_BGR2GRAY)
    gray = original_gray.copy()
    blue, green, red = cv2.split(snippet)
    # The orange task decoration can overlap a dark progress digit.
    tinted = (red.astype(np.int16) - blue > 45) & (green.astype(np.int16) - blue > 12)
    gray[tinted] = 255
    enlarged = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    _, binary = cv2.threshold(enlarged, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    padded = cv2.copyMakeBorder(binary, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    source = f"progress-{label}.png"
    values = read_progress_values(trace, padded, source)
    if len(values) != 1:
        # Keep the dark strokes where removing the orange overlay breaks a digit.
        dark = cv2.resize(original_gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        _, dark = cv2.threshold(dark, 135, 255, cv2.THRESH_BINARY)
        x, y, width, height = cv2.boundingRect(255 - dark)
        if width > 1 and height > 1:
            tight = cv2.resize(dark[y:y + height, x:x + width], None, fx=0.75, fy=0.75, interpolation=cv2.INTER_AREA)
            retry = cv2.copyMakeBorder(tight, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
            source = f"progress-{label}-dark.png"
            values = read_progress_values(trace, retry, source)
    if len(values) != 1:
        # The OCR engine can discard a standalone ratio but read it next to the task title.
        title_and_progress = crop(image, (max(0, left - 8), max(0, top - 8), min(right + 190, 820), bottom + 8))
        context = cv2.resize(title_and_progress, None, fx=1.4, fy=1.4, interpolation=cv2.INTER_CUBIC)
        source = f"progress-{label}-title.png"
        values = read_progress_values(trace, context, source)
    if len(values) != 1:
        points = cv2.findNonZero(255 - binary)
        if points is not None:
            x, y, width, height = cv2.boundingRect(points)
            tight = binary[y:y + height, x:x + width]
            for scale in (0.75, 1.0, 0.5):
                resized = cv2.resize(tight, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                retry = cv2.copyMakeBorder(resized, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
                source = f"progress-{label}-retry-{scale}.png"
                values = read_progress_values(trace, retry, source)
                if len(values) == 1:
                    break
    if len(values) != 1:
        raise CountUnreadable(f"未能读取任务进度，请检查 progress-{label}.png。")
    done, total = values[0]
    trace.last_progress = (vision.task.key, snippet.copy(), done, total, source)
    trace.record("progress", completed=done, total=total, file=source)
    return done, total


class Trace:
    def __init__(self, mode, *, allow_app_launch=False, quiet=False):
        self.directory = ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.directory.mkdir(parents=True)
        self.stage = None
        self.screenshot_index = 0
        self.last_progress = None
        self.ocr_samples = {}
        self.allow_app_launch = allow_app_launch
        self.quiet = quiet
        self.record("start", mode=mode)

    def progress(self, message):
        if not self.quiet:
            print(message, flush=True)

    def record(self, event, **fields):
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, **fields}
        if self.stage is not None:
            entry.setdefault("stage", self.stage)
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def execution_summary(self):
        stages = {}
        summary = {"stages": stages, "usb_waits": 0}
        recovery_fields = {
            "stage_recovery": "recoveries",
            "app_jump_restart_mgame": "recoveries",
            "ad_recovery": "ad_recoveries",
            "game60_recovery": "game_return_recoveries",
            "browse_round_restarting": "round_restarts",
            "app_jump_total_recaptured": "total_recaptures",
            "app_jump_total_changed": "total_changes",
            "app_jump_progress_retry": "progress_recaptures",
            "app_jump_progress_recovered": "progress_recaptures_succeeded",
            "app_jump_card_retry": "card_recaptures",
            "app_jump_card_recovered": "card_recaptures_succeeded",
            "round_progress_list_refresh": "reward_progress_refreshes",
            "round_progress_advanced": "progress_advances",
            "app_start_declined": "launch_prompts_declined",
        }
        stage_results = {"stage_deferred", "stage_unsettled", "stage_finished"}
        stage_statuses = {"stage_started": "running", "stage_deferred": "deferred",
                          "stage_unsettled": "pending", "stage_finished": "processed", "stopped": "stopped"}
        with (self.directory / "events.jsonl").open(encoding="utf-8") as log:
            for line in log:
                entry = json.loads(line)
                event = entry["event"]
                if event == "usb_reconnect_wait":
                    summary["usb_waits"] += 1
                if event == "run_started":
                    summary.update(task=entry["task"], status="running", started_at=entry["time"])
                    for field in ("pid", "quiet", "allow_app_launch"):
                        if field in entry:
                            summary[field] = entry[field]
                if event == "device_ready":
                    summary["device_ready_at"] = entry["time"]
                if event == "stages_ready":
                    summary["startup_elapsed_seconds"] = entry["elapsed_seconds"]
                if event == "phase_transition":
                    summary["last_phase_transition"] = {
                        "previous": entry["previous"], "next": entry["next"], "at": entry["time"],
                    }
                    if "elapsed_seconds" in entry:
                        summary["last_phase_transition"]["elapsed_seconds"] = entry["elapsed_seconds"]
                if event in {"run_finished", "stopped"}:
                    summary["status"] = entry.get("status", "completed") if event == "run_finished" else "stopped"
                    if "exit_code" in entry:
                        summary["exit_code"] = entry["exit_code"]
                    summary["ended_at"] = entry["time"]
                    summary.pop("active_stage", None)
                    if "elapsed_seconds" in entry:
                        summary["elapsed_seconds"] = entry["elapsed_seconds"]
                if event == "phase_pending":
                    summary["pending_phase"] = {"stage": entry.get("stage", "all"), "reason": entry["reason"]}
                if event == "stopped":
                    summary["stop_reason"] = entry["reason"]
                    if "stage" in entry:
                        summary["stop_stage"] = entry["stage"]
                if event == "stage_started":
                    summary["active_stage"] = entry["stage"]
                    summary.pop("ending_screenshot", None)
                    summary.pop("ending_chances", None)
                if event == "screenshot" and entry.get("state") == "stage-end":
                    summary["ending_screenshot"] = entry["file"]
                    if "chances" in entry:
                        summary["ending_chances"] = entry["chances"]
                if event == "screenshot" and entry.get("state") == "stopped":
                    summary["stop_screenshot"] = entry["file"]
                    if "chances" in entry:
                        summary["stop_chances"] = entry["chances"]
                if event == "screenshot" and entry.get("state") == "phase-pending":
                    summary["pending_screenshot"] = entry["file"]
                if "stage" not in entry:
                    continue
                stage = stages.setdefault(entry["stage"], {})
                if event in stage_statuses:
                    stage["status"] = stage_statuses[event]
                if event in stage_results and "elapsed_seconds" in entry:
                    stage["elapsed_seconds"] = round(stage.get("elapsed_seconds", 0) + entry["elapsed_seconds"], 1)
                if event in stage_results:
                    summary.pop("active_stage", None)
                if event == "screenshot" and entry.get("state") == "stage-end":
                    stage["ending_screenshot"] = entry["file"]
                    if "chances" in entry:
                        stage["ending_chances"] = entry["chances"]
                        if "starting_chances" in stage:
                            stage["chances_delta"] = entry["chances"] - stage["starting_chances"]
                            if stage["chances_delta"] < 0:
                                stage["chances_decreased"] = True
                if event == "screenshot" and entry.get("state") == "app-jump-start" and "chances" in entry:
                    stage.setdefault("starting_chances", entry["chances"])
                if event == "screenshot" and entry.get("state") in {"stage-unsettled", "phase-pending"}:
                    stage["pending_screenshot"] = entry["file"]
                    if "chances" in entry:
                        stage["pending_chances"] = entry["chances"]
                if event in {"stage_deferred", "stage_unsettled"}:
                    stage["pending"] = entry["reason"]
                elif event == "stage_finished":
                    stage.pop("pending", None)
                    stage.pop("pending_screenshot", None)
                    stage.pop("pending_chances", None)
                elif event in recovery_fields:
                    field = recovery_fields[event]
                    stage[field] = stage.get(field, 0) + 1
                elif event in {"progress", "task_complete", "app_jump_progress"} and "total" in entry:
                    previous_total = stage.get("progress", "").partition("/")[2]
                    if event == "app_jump_progress" and previous_total and int(previous_total) != entry["total"]:
                        stage.setdefault("initial_total", int(previous_total))
                    stage["progress"] = f"{entry['completed']}/{entry['total']}"
                elif event in {"game60_confirmed", "timed_confirmed"}:
                    stage["confirmed"] = stage.get("confirmed", 0) + 1
                    summary["last_confirmed_chances"] = entry["after"]
                elif event == "timed_verification_pending":
                    stage["pending_verification"] = entry["pending"]
        pending_stages = [key for key, stage in stages.items() if "pending" in stage]
        if pending_stages:
            summary["pending_stages"] = pending_stages
        return summary

    def snapshot(self, phone, state, *, image=None, component=None):
        try:
            component = component if component is not None else phone.foreground_component()
            image = phone.capture(calibrated=False) if image is None else image
            self.screenshot_index += 1
            filename = f"screen-{self.screenshot_index:03d}-{state}.jpg"
            scaled = cv2.resize(image, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", scaled, [cv2.IMWRITE_JPEG_QUALITY, 83])
            if not ok:
                raise Stop("无法编码诊断截图。")
            (self.directory / filename).write_bytes(data.tobytes())
            evidence = {}
            if (state in {"stage-end", "app-jump-start", "stage-unsettled", "phase-pending", "stopped"}
                    and component and component[0] == MGAME and image.shape[1::-1] == SIZE
                    and Vision().match(image, "panel", (270, 555, 800, 688))):
                chances = recognize_timed_count(image)
                if chances is not None:
                    evidence["chances"] = chances
            self.record("screenshot", state=state, component=component, file=filename, **evidence)
        except (Stop, OSError, cv2.error) as exc:
            self.record("screenshot_unavailable", state=state, component=component, reason=str(exc))

    def evidence(self, image, state, box, filename):
        regions = {
            "profile": (850, max(735, box[1] - 8), 1055, min(1180, box[3] + 10)) if box else None,
            "coins": (0, 690, 255, 855),
            "task": (0, max(699, box[1] - 48), 1048, min(2350, box[3] + 68)) if box else None,
            "ad": (140, 1450, 940, 1625),
            "reward": (325, 695, 825, 1030),
            "reward_final": (325, 720, 825, 1060),
        }
        region = regions.get(state)
        if not region:
            return
        image = image.copy()
        if state == "profile":
            image[973:1007, 895:1000] = 0
        if box:
            cv2.rectangle(image, box[:2], box[2:], (0, 0, 255), 3)
            cv2.drawMarker(image, center(box), (0, 0, 255), cv2.MARKER_CROSS, 24, 3)
        save_image(self.directory / filename, crop(image, region))


def observe(image, vision, trace=None):
    state, box = vision.identify(image)
    if state == "unknown" and vision.task.key == "promo" and trace:
        box = vision.promo_button(image, trace)
        if box:
            return "ad", box
    return state, box


def is_travel_promo(image, trace):
    title = read_ocr(trace, crop(image, (345, 268, 745, 341)), "promo-travel-title.png", reuse=True)
    return "境外酒店" in re.sub(r"\s+", "", title)


def is_lowprice_promo(image, vision):
    return bool(vision.match(image, "promo_lowprice", (75, 110, 360, 230), 0.90))


def is_ranked_promo(image, trace):
    banner = crop(image, (120, 295, 1000, 460))
    blue, green, red = cv2.split(banner)
    old_layout = np.mean((blue > 145) & (red > 70)) >= 0.45
    orange_layout = np.mean((red > 220) & (green > 85) & (green < 205) & (blue < 100)) >= 0.45
    if old_layout:
        title = read_ocr(trace, banner, "promo-rank-title.png", reuse=True)
        if re.search(r"好评榜|人气榜|热销榜|排行榜", re.sub(r"\s+", "", title)):
            return True
        if np.mean((blue > 145) & (red > 70) & (green < 105)) >= 0.45:
            title = read_ocr(trace, crop(image, (194, 331, 889, 432)), "promo-purple-rank-title.png", reuse=True)
            if "销量榜" in re.sub(r"\s+", "", title):
                return True
    if not orange_layout:
        return False
    title = read_ocr(trace, crop(image, (198, 301, 883, 417)), "promo-sales-rank-title.png", reuse=True)
    if "销量榜" not in re.sub(r"\s+", "", title):
        return False
    trend = read_ocr(trace, crop(image, (400, 722, 705, 778)), "promo-sales-rank-tab.png", reuse=True)
    return "趋势榜" in re.sub(r"\s+", "", trend)


def promo_fullscreen_button(image, activity, trace):
    if activity == PROMO_PORTRAIT_AD:
        banner, button = (125, 50, 690, 141), (370, 1610, 710, 1740)
        instruction, label = "app体验15秒", "了解更多"
    elif activity == PROMO_VIDEO_AD:
        banner, button = (25, 169, 448, 256), (430, 2130, 640, 2230)
        instruction, label = "点击立得丰富奖励", "启动"
    elif activity == PROMO_SIGMOB_AD:
        banner, button = (290, 174, 616, 255), (400, 1478, 660, 1570)
        instruction, label = "浏览6秒领取奖励", "立即前往"
    else:
        return None
    text = read_ocr(trace, crop(image, banner), "promo-fullscreen-banner.png", reuse=True)
    instruction_matches = instruction in re.sub(r"\s+", "", text).lower()
    if instruction_matches:
        text = read_ocr(trace, crop(image, button), "promo-fullscreen-button.png", reuse=True)
        if re.sub(r"\s+", "", text) == label:
            return button
    if activity == PROMO_VIDEO_AD:
        card = crop(image, (370, 1091, 710, 1556))
        text = read_ocr(trace, card, "promo-video-end-card.png", reuse=True)
        compact = re.sub(r"\s+", "", text)
        if "启动" in compact and "重新播放" in compact and any(
            app in compact for app in ("百度地图", "快手极速版")
        ):
            return PROMO_VIDEO_END_BUTTON
    if instruction_matches and activity == PROMO_PORTRAIT_AD:
        app = read_ocr(trace, crop(image, (440, 1900, 645, 1988)), "promo-fullscreen-app.png", reuse=True)
        if re.sub(r"\s+", "", app) != "抖音":
            return None
        text = read_ocr(trace, crop(image, DOUYIN_OPEN_BUTTON), "promo-fullscreen-button.png", reuse=True)
        if re.sub(r"\s+", "", text) == "点击打开或下载第三方应用":
            return DOUYIN_OPEN_BUTTON
    return None


def is_ad_web_store(image, vision):
    return bool(vision.match(image, "ad_web_store", (340, 112, 745, 233), 0.88))


def is_ad_web_mangotv(image, vision):
    return bool(vision.match(image, "ad_web_mangotv", (142, 600, 943, 875), 0.93))


def close_ad_webview(phone, vision, image, trace):
    if phone.foreground_component() != [MGAME, AD_WEBVIEW]:
        return False
    header = (340, 112, 745, 233)
    if vision.match(image, "ad_web_error", header):
        state = "ad-web-error"
    elif is_ad_web_store(image, vision):
        state = "ad-web-store"
    elif vision.match(image, "ad_web_qqlive", (24, 264, 365, 374), 0.93):
        state = "ad-web-qqlive"
    elif is_ad_web_mangotv(image, vision):
        state = "ad-web-mangotv"
    else:
        body = crop(image, (80, 280, 1000, 2240))
        white = cv2.inRange(body, (249, 249, 249), (255, 255, 255))
        if cv2.countNonZero(white) <= white.size * 0.995:
            return False
        state = "ad-web-blank"
    close = vision.match(image, "ad_web_close", (150, 112, 263, 228))
    if close is None or phone.foreground_component() != [MGAME, AD_WEBVIEW]:
        return False
    phone.tap(center(close))
    trace.record("ad_webview_closed", state=state, point=center(close))
    trace.snapshot(phone, state, image=image, component=[MGAME, AD_WEBVIEW])
    return True


def match_app_start_target(image, lines, targets):
    text = "".join(label for label, _ in lines).casefold().replace("白度极速版", "百度极速版")
    if "美团想要打开" not in text:
        return None
    request = re.search(r"美团想要打开([^,，]+)[,，]是否允许", text)
    for name, package in targets.items():
        if request and request[1] == name.casefold():
            return package
        if name in APP_START_NAME_TEMPLATES:
            filename, region, threshold = APP_START_NAME_TEMPLATES[name]
            title = cv2.cvtColor(crop(image, region), cv2.COLOR_BGR2GRAY)
            scores = cv2.matchTemplate(title, load_templates()[filename], cv2.TM_CCOEFF_NORMED)
            if cv2.minMaxLoc(scores)[1] >= threshold:
                return package
    return None


def respond_to_app_start_prompt(phone, trace, *, launch_targets=None):
    if not trace:
        return False
    allow = launch_targets is not None
    if allow and not trace.allow_app_launch:
        return False
    choice = "始终允许" if allow else "拒绝"
    left, top, right, bottom = (85, 1740, 1000, 2300) if allow else (85, 1750, 1000, 2275)
    target = None
    for attempt in range(2):
        if attempt:
            time.sleep(0.35)
        if phone.foreground_component() != APP_START_PROMPT:
            return False
        try:
            image = phone.capture()
        except CaptureUnavailable:
            continue
        result = read_ocr(trace, crop(image, (left, top, right, bottom)), "app-start-prompt.png", layout=True, reuse=True)
        lines = [(re.sub(r"\s+", "", line["text"]), line["box"]) for line in json.loads(result)]
        labels = {label for label, _ in lines}
        buttons = [box for label, box in lines if label == choice]
        if not {"启动应用", "始终允许", "拒绝"} <= labels or len(buttons) != 1:
            continue
        target = match_app_start_target(image, lines, launch_targets) if allow else None
        if not allow or target:
            break
    else:
        return False
    if phone.foreground_component() != APP_START_PROMPT:
        return False
    x, y = center(tuple(round(value) for value in buttons[0]))
    point = (left + x, top + y)
    if allow and (point[0] < 580 or point[1] < 2080):
        return False
    phone.adb_call("shell", "input", "tap", *map(str, point))
    if allow:
        trace.snapshot(phone, "app-start-allowed", image=image, component=APP_START_PROMPT)
        trace.record("app_start_allowed", package=target, point=point)
        return target
    trace.snapshot(phone, "app-start-declined", image=image, component=APP_START_PROMPT)
    trace.record("app_start_declined", point=point)
    return True


def dismiss_app_start_prompt(phone, trace):
    return respond_to_app_start_prompt(phone, trace)


def wait_for_page(phone, vision, wanted, timeout=10, trace=None, *, settling=False):
    deadline = time.monotonic() + timeout
    state = "unknown"
    entry_failed = False
    closed_webviews = 0
    returned_from_lock = False
    returned_from_market = False
    qqlive_return_tapped = False
    while time.monotonic() < deadline:
        try:
            image = phone.frame()
        except ForegroundChanged:
            package = phone.foreground()
            if "promo_landing" in wanted and package == APP_LOCK:
                if (trace and trace.allow_app_launch and vision.task.key in {"page", "goods"}
                        and phone.foreground_component() == APP_START_PROMPT):
                    return None, "promo_external", None
                if dismiss_app_start_prompt(phone, trace):
                    raise LandingUnconfirmed("已关闭广告的启动应用提示，重新核对任务进度。")
            if settling and package == APP_LOCK and not returned_from_lock:
                if not dismiss_app_start_prompt(phone, trace) and phone.foreground() == APP_LOCK:
                    trace.snapshot(phone, "settling-app-lock")
                    phone.return_to_mgame()
                returned_from_lock = True
                wanted = wanted | {"ad"}
                deadline = time.monotonic() + timeout
            if settling and package == MARKET_AD_CARD[0] and not returned_from_market:
                component = phone.foreground_component()
                if component == MARKET_AD_CARD:
                    trace.snapshot(phone, "settling-market-card", component=component)
                    phone.return_to_mgame()
                    returned_from_market = True
                    deadline = time.monotonic() + timeout
            if settling and package == "com.tencent.qqlive" and not qqlive_return_tapped:
                qqlive_return_tapped = tap_qqlive_return(phone, vision, trace)
                if qqlive_return_tapped:
                    deadline = time.monotonic() + timeout
            if "promo_landing" in wanted and package in PROMO_EXTERNAL_APPS:
                return None, "promo_external", None
            time.sleep(0.45)
            continue
        except CaptureUnavailable:
            time.sleep(0.45)
            continue
        if "ad" in wanted and not entry_failed:
            failed = vision.match(image, "entry_failed", (290, 1090, 795, 1275), 0.87)
            if failed:
                if trace:
                    save_image(trace.directory / "entry-failed.png", crop(image, failed))
                    trace.record("entry_rejected")
                entry_failed = True
                # Give a late page transition time to arrive after the reported error.
                deadline = min(deadline, time.monotonic() + 3)
        state, box = observe(image, vision, trace)
        if state == "unknown" and "promo_landing" in wanted:
            component = phone.foreground_component()
            if component in ([MGAME, PROMO_ACTIVITY], [MGAME, PROMO_SEARCH]) or (
                component == [MGAME, PROMO_GROUP]
                and vision.match(image, "promo_group_home", (80, 115, 550, 210))
            ):
                state = "promo_landing"
            elif component == [MGAME, PROMO_WEBVIEW] and is_travel_promo(image, trace):
                return image, "promo_travel", None
            elif component[0] == MGAME and component[1] in {PROMO_WEBVIEW, GAME_ACTIVITY} and is_lowprice_promo(image, vision):
                return image, "promo_lowprice", None
            elif component == [MGAME, PROMO_LIVE]:
                return image, "promo_live", None
            elif trace and component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
                close = vision.match(image, "elephant_verification_close", (880, 655, 1030, 976), 0.94)
                if close and phone.foreground_component() == component:
                    trace.snapshot(phone, "promo-verification-dismissed", image=image, component=component)
                    phone.tap(center(close))
                    trace.record("verification_dismissed", activity=component[1], point=center(close))
                    raise LandingUnconfirmed("优惠活动出现验证，已关闭并返回任务列表核对进度。")
            elif component[0] == MGAME and trace and component[1] in {PROMO_PORTRAIT_AD, PROMO_VIDEO_AD, PROMO_SIGMOB_AD}:
                if promo_fullscreen_button(image, component[1], trace):
                    return image, "promo_fullscreen_ad", None
            elif component == [MGAME, GAME_ACTIVITY] and vision.match(
                image, "promo_activity_restricted", (150, 470, 945, 666), 0.93
            ):
                if trace:
                    trace.snapshot(phone, "promo-activity-restricted", image=image, component=component)
                raise LandingUnconfirmed("平台提示暂不支持参与此活动，返回任务列表核对进度。")
            elif component == [MGAME, GAME_ACTIVITY] and vision.match(
                image, "promo_farm", (121, 755, 620, 958)
            ):
                return image, "promo_farm", None
            elif component == [MGAME, PROMO_ATTRACTION] and vision.match(
                image, "promo_attraction", (22, 975, 276, 1050)
            ):
                return image, "promo_attraction", None
            elif trace and component == [MGAME, MRN_BASE_ACTIVITY] and is_store_detail(image, trace, lower_tabs=True):
                return image, "promo_store", None
            elif component[0] == MGAME and is_ranked_promo(image, trace):
                return image, "promo_rank", None
        if state in wanted:
            return image, state, box
        if state == "unknown" and settling and closed_webviews < 3:
            if close_ad_webview(phone, vision, image, trace):
                closed_webviews += 1
                deadline = time.monotonic() + timeout
        time.sleep(0.45)
    if entry_failed:
        raise LandingUnconfirmed("Mgame提示「操作失败，请稍后重试」，未确认本轮开始。")
    raise LandingUnconfirmed(f"等待页面超时，预期 {', '.join(sorted(wanted))}，最后识别为 {state}。")


def tap_verified(phone, vision, trace, expected, label="", progress=None, *, next_states=()):
    image = phone.frame()
    state, box = observe(image, vision, trace)
    if next_states and (state != expected or box is None):
        if state == "unknown":
            image, state, box = wait_for_page(phone, vision, {expected, *next_states}, timeout=3)
        if state in next_states:
            trace.record("entry_already_open", expected=expected, state=state)
            return image
    if state != expected or box is None:
        if expected == "task" or next_states:
            raise LandingUnconfirmed(f"点击前页面已变化：{state}。")
        raise Stop(f"点击前页面已变化：{state}。")
    if progress is not None and read_progress(image, vision, trace, f"{label}-before-tap") != progress:
        raise Stop("点击前任务进度已变化。")
    trace.evidence(image, state, box, f"click-{state}{label}.png")
    trace.record("tap", state=state, point=center(box))
    phone.tap(center(box))
    return image


def dismiss_ad(phone, vision, trace):
    deadline = time.monotonic() + 5
    while True:
        component = phone.foreground_component()
        image = phone.frame()
        state, _ = observe(image, vision, trace)
        if state in {"reward", "reward_final", "list", "task", "task_unavailable", "coins", "profile"}:
            trace.record("ad_changed_before_dismiss", state=state)
            return
        if state != "ad":
            raise LandingUnconfirmed("关闭前广告页面已变化。")
        close = vision.match(image, "ad_close", (479, 1675, 603, 1890))
        if close and component[0] == MGAME and phone.foreground_component() == component:
            phone.tap(center(close))
            trace.record("ad_dismissed")
            return
        if time.monotonic() >= deadline:
            if component[0] != MGAME or phone.foreground_component() != component:
                raise LandingUnconfirmed("无法确认已有广告的关闭按钮。")
            trace.snapshot(phone, "ad-close-obscured", image=image, component=component)
            phone.back()
            trace.record("ad_dismiss_back")
            return
        time.sleep(0.35)


def find_task(phone, vision, trace, *, allow_missing=False, page=None):
    listing = {"list", "task", "task_unavailable"}
    rewards = {"reward", "reward_final"}
    if page is None:
        image = phone.frame()
        state, _ = vision.identify(image)
    else:
        image, state, _ = page
    if state == "unknown" and phone.open_profile_from_main(image, trace):
        image, state, _ = wait_for_page(phone, vision, {"profile"})
    if state == "profile":
        tap_verified(phone, vision, trace, "profile", next_states={"coins"})
        image, state, _ = wait_for_page(phone, vision, {"coins"})
    if state == "coins":
        tap_verified(phone, vision, trace, "coins", next_states=listing | rewards)
        image, state, _ = wait_for_page(phone, vision, listing | rewards)
    saw_top = False
    for down in (False, True):
        still = 0
        for step in range(17):
            if state in rewards:
                trace.snapshot(phone, "list-late-reward", image=image)
                _, (image, state, _) = dismiss_reward(phone, vision, trace)
                if state not in listing:
                    image, state, _ = wait_for_page(phone, vision, listing)
            if state in {"task", "task_unavailable"}:
                return image
            if state != "list":
                raise Stop("请先打开领币页首页，或关闭已有弹窗后再运行。")
            if not down and vision.match(image, "list_top", (178, 700, 475, 1000)):
                saw_top = True
                break
            if down and saw_top and vision.match(image, "list_end", (410, 1770, 716, 2320)):
                if allow_missing:
                    return None
                break
            if step == 16:
                break
            previous = crop(image, (32, 705, 1045, 2320))
            phone.scroll(down)
            time.sleep(0.4)
            image = phone.frame()
            state, _ = vision.identify(image)
            current = crop(image, (32, 705, 1045, 2320))
            still = still + 1 if state == "list" and cv2.norm(previous, current, cv2.NORM_L1) / current.size < 0.35 else 0
            if still >= 2:
                if not down:
                    saw_top = True
                break
    if state in {"task", "task_unavailable"}:
        return image
    raise Stop(f"未找到可执行的“{vision.task.name}”。")


def tap_qqlive_return(phone, vision, trace):
    component = phone.foreground_component()
    if component[0] != "com.tencent.qqlive":
        return False
    try:
        image = phone.capture()
    except CaptureUnavailable as exc:
        trace.record("screenshot_unavailable", state="external-return", reason=str(exc))
        return False
    button = vision.match(image, "ad_external_return", (0, 1770, 406, 2290), 0.88)
    if not button or phone.foreground_component() != component:
        return False
    phone.adb_call("shell", "input", "tap", *map(str, center(button)))
    trace.snapshot(phone, "external-return", image=image, component=component)
    return True


def wait_for_landing_unlock(phone, trace, landing_apps, timeout, *, announce=True):
    trace.record("app_lock_wait", seconds=timeout)
    if announce:
        print(f"广告落地页需要在手机上解锁，等待 {timeout} 秒。", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        package = component[0]
        if is_landing_app(component, landing_apps):
            trace.record("app_lock_unlocked", package=package)
            return package
        if package == MGAME and announce:
            break
        time.sleep(0.5)
    return APP_LOCK


def is_landing_app(component, landing_apps, *, allow_novel=False):
    return component[0] in landing_apps or component == WECHAT_AD or (allow_novel and component == BROWSE_NOVEL_AD)


def browse_goods_ad_webview(phone, vision, trace, image, seconds, *, mangotv=False):
    component = [MGAME, AD_WEBVIEW]
    page = "ad-web-mangotv-landing" if mangotv else "ad-web-store-landing"
    match = is_ad_web_mangotv if mangotv else is_ad_web_store
    duration = seconds + 2
    deadline = time.monotonic() + duration
    trace.record("landing", page="ad_web_mangotv" if mangotv else "ad_web_store", duration=duration)
    trace.snapshot(phone, page, image=image, component=component)
    while time.monotonic() < deadline:
        if phone.foreground_component() != component:
            raise LandingUnconfirmed("浏览期间已离开站内广告落地页。")
        time.sleep(max(0, min(0.4, deadline - time.monotonic())))
    if phone.foreground_component() != component:
        raise LandingUnconfirmed("计时结束时站内广告落地页不在前台。")
    fresh = phone.frame()
    if not match(fresh, vision) or not close_ad_webview(phone, vision, fresh, trace):
        raise LandingUnconfirmed("计时结束时未能确认站内广告落地页的退出按钮。")


def browse_external(phone, vision, trace, *, seconds=None, unlock_timeout=0):
    landing_apps = LANDING_APPS | PROMO_EXTERNAL_APPS | GOODS_EXTERNAL_APPS
    repeated_browse = vision.task.key in {"page", "goods"}
    allow_launch = trace.allow_app_launch and repeated_browse
    if allow_launch:
        landing_apps |= BROWSE_APP_LAUNCH_TARGETS.values()
    seconds = vision.task.seconds if seconds is None else seconds
    deadline = time.monotonic() + 10
    unrecognized_since = None
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        package = component[0]
        if is_landing_app(component, landing_apps, allow_novel=repeated_browse) or package == APP_LOCK:
            break
        if vision.task.key == "goods" and component == [MGAME, AD_WEBVIEW]:
            image = phone.frame()
            if vision.match(image, "ad_web_error", (340, 112, 745, 233)):
                raise LandingUnconfirmed("广告落地页显示网页无法打开，返回任务列表核对进度。")
            if is_ad_web_store(image, vision):
                browse_goods_ad_webview(phone, vision, trace, image, seconds)
                return False
            if is_ad_web_mangotv(image, vision) and vision.match(image, "ad_web_close", (150, 112, 263, 228)):
                browse_goods_ad_webview(phone, vision, trace, image, seconds, mangotv=True)
                return False
        if package and package != MGAME:
            # A launch activity may transition to the destination or the OS lock screen.
            now = time.monotonic()
            if unrecognized_since is None:
                unrecognized_since = now
            elif now - unrecognized_since >= 3:
                raise LandingUnconfirmed(f"广告跳转到未识别的应用 {package}。")
        else:
            unrecognized_since = None
        time.sleep(0.4)
    else:
        raise LandingUnconfirmed("未确认落地应用，无法开始计时。")
    if package == APP_LOCK and allow_launch:
        target = respond_to_app_start_prompt(phone, trace, launch_targets=BROWSE_APP_LAUNCH_TARGETS)
        if target:
            package = wait_for_landing_unlock(phone, trace, {target}, 8, announce=False)
            unlock_timeout = 0
    if package == APP_LOCK and unlock_timeout:
        package = wait_for_landing_unlock(phone, trace, landing_apps, unlock_timeout)
        unlock_timeout = 0
    started = time.monotonic()
    trace.record("landing", package=package)
    if package != APP_LOCK:
        trace.snapshot(phone, "external-landing")
        until = started + seconds + 2
        last_allowed = time.monotonic()
        while time.monotonic() < until:
            component = phone.foreground_component()
            foreground = component[0]
            if foreground == APP_LOCK:
                if unlock_timeout:
                    foreground = wait_for_landing_unlock(phone, trace, landing_apps, unlock_timeout)
                    unlock_timeout = 0
                if foreground == APP_LOCK:
                    package = APP_LOCK
                    break
                component = phone.foreground_component()
                foreground = component[0]
                package = foreground
                last_allowed = time.monotonic()
                until = last_allowed + seconds + 2
            if is_landing_app(component, landing_apps, allow_novel=repeated_browse):
                last_allowed = time.monotonic()
                if foreground != package:
                    trace.record("landing_changed", previous=package, package=foreground)
                    package = foreground
                    until = last_allowed + seconds + 2
            elif foreground is not None or time.monotonic() - last_allowed > 1.5:
                raise LandingUnconfirmed(f"浏览期间前台应用变化：{foreground}。")
            time.sleep(0.35)
        if package != APP_LOCK:
            component = phone.foreground_component()
            if component[0] != package or not is_landing_app(component, landing_apps, allow_novel=repeated_browse):
                raise LandingUnconfirmed("计时结束时广告落地页不在前台。")
    if package == APP_LOCK:
        trace.record("app_lock_return")
        if dismiss_app_start_prompt(phone, trace):
            return True
        trace.snapshot(phone, "app-lock")
    elif package == "com.tencent.qqlive" and tap_qqlive_return(phone, vision, trace):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if phone.foreground() == MGAME:
                return False
            time.sleep(0.35)
    phone.return_to_mgame()
    if package == APP_JUMP_TARGETS["芒果TV"]:
        phone.close_mango_pip(trace)
    return package == APP_LOCK


def browse_one(phone, vision, trace, before, progress):
    label = f"-{vision.task.key}-{progress[0] + 1}"
    task_frame = tap_verified(phone, vision, trace, "task", label, progress)
    seconds = vision.task_wait_seconds(task_frame)
    wanted = {"ad", "promo_landing"}
    landing, state, _ = wait_for_page(phone, vision, wanted, timeout=18, trace=trace)
    if landing is not None:
        trace.snapshot(phone, state, image=landing)
    locked = False
    if state in {"promo_landing", "promo_travel", "promo_live", "promo_farm", "promo_attraction", "promo_rank", "promo_lowprice", "promo_store"}:
        browse_promo_page(phone, vision, trace, page=state, seconds=seconds)
    elif state == "promo_external":
        locked = browse_external(phone, vision, trace, seconds=seconds)
    elif state == "promo_fullscreen_ad":
        component = phone.foreground_component()
        if component[0] != MGAME:
            raise LandingUnconfirmed("点击前全屏广告已离开前台。")
        button = promo_fullscreen_button(phone.frame(), component[1], trace)
        if button == DOUYIN_OPEN_BUTTON:
            packages = phone.adb_call("shell", "pm", "list", "packages", DOUYIN_PACKAGE).decode().splitlines()
            if f"package:{DOUYIN_PACKAGE}" not in packages:
                raise LandingUnconfirmed("未找到已安装的抖音，无法打开广告落地应用。")
        if not button or phone.foreground_component() != component:
            raise LandingUnconfirmed("点击前无法确认全屏广告按钮。")
        phone.tap(center(button))
        trace.record("promo_fullscreen_tap", activity=component[1], point=center(button))
        seconds = {PROMO_PORTRAIT_AD: 15, PROMO_SIGMOB_AD: 6}.get(component[1], seconds)
        locked = browse_external(phone, vision, trace, seconds=seconds, unlock_timeout=25)
    else:
        tap_verified(phone, vision, trace, "ad", label)
        # The ad dialog can independently require up to ten seconds.
        seconds = max(seconds, 10) if vision.task.key == "promo" else seconds
        locked = browse_external(phone, vision, trace, seconds=seconds)
    wanted = {"reward", "reward_final"}
    if locked:
        wanted.add("ad")
    after, state, _ = wait_for_page(
        phone, vision, wanted, timeout=12, trace=trace,
        settling=True,
    )
    if state == "ad":
        trace.snapshot(phone, "blocked-ad", image=after)
        dismiss_ad(phone, vision, trace)
        page = wait_for_page(phone, vision, {"task", "task_unavailable", "list", "reward", "reward_final"})
        after, state, _ = page
        if state in {"task", "task_unavailable", "list"}:
            trace.record("blocked_ad_retry", task=vision.task.key)
            # The panel can redraw the task row after dismissing an ad.
            return None, None
    trace.snapshot(phone, state, image=after)
    trace.evidence(after, state, None, f"reward{label}.png")
    before_count, after_count = crop(before, CHANCES), crop(after, CHANCES)
    proof = np.concatenate((before_count, after_count), axis=1)
    save_image(trace.directory / f"chances-before-after{label}.png", proof)
    trace.record("confirmed", task=vision.task.key, reward_chances=vision.task.reward)
    trace.progress(f"{vision.task.name}本轮结算 +{vision.task.reward} 次。")
    return state, None


def close_promo_live(phone, vision, trace):
    for _ in range(4):
        if phone.foreground_component() != [MGAME, PROMO_LIVE]:
            return
        image = phone.frame()
        follow = vision.match(image, "live_follow", (400, 2155, 686, 2330)) or vision.match(
            image, "live_follow_heading", (230, 1660, 870, 1780), 0.88,
        )
        if follow:
            target = "follow_popup"
            close = vision.match(image, "live_follow_close", (970, 1585, 1048, 1850), 0.88)
        elif close := vision.match(image, "live_products_close", (966, 455, 1067, 575), 0.90):
            target = "products"
        else:
            target = "room"
            close = vision.match(image, "live_exit", (962, 144, 1046, 219), 0.78)
            if close is None:
                close = vision.match(image, "live_exit", (962, 144, 1046, 219), 0.94, white_mask=True)
        if close is None:
            break
        if phone.foreground_component() != [MGAME, PROMO_LIVE]:
            return
        phone.tap(center(close))
        trace.record("live_close_tapped", target=target, point=center(close))
        time.sleep(0.75)
    if phone.foreground_component() != [MGAME, PROMO_LIVE]:
        return
    raise LandingUnconfirmed("无法确认直播页关闭按钮。")


def browse_promo_page(phone, vision, trace, *, page="promo_landing", seconds=None):
    duration = (vision.task.seconds if seconds is None else seconds) + 2
    trace.record("landing", page=page, duration=duration)
    activity = {
        "promo_travel": PROMO_WEBVIEW, "promo_live": PROMO_LIVE, "promo_farm": GAME_ACTIVITY,
        "promo_attraction": PROMO_ATTRACTION,
        "promo_store": MRN_BASE_ACTIVITY,
    }.get(page)
    if page in {"promo_rank", "promo_lowprice"}:
        activity = phone.foreground_component()[1]
    if page == "promo_lowprice" and activity not in {PROMO_WEBVIEW, GAME_ACTIVITY}:
        raise LandingUnconfirmed("未确认低价好物页仍在前台。")
    deadline = time.monotonic() + duration
    while True:
        if activity:
            on_page = phone.foreground_component() == [MGAME, activity]
        else:
            component = phone.foreground_component()
            on_page = component in ([MGAME, PROMO_ACTIVITY], [MGAME, PROMO_SEARCH]) or (
                component == [MGAME, PROMO_GROUP]
                and vision.match(phone.frame(), "promo_group_home", (80, 115, 550, 210))
            ) or vision.identify(phone.frame())[0] == "promo_landing"
        if not on_page:
            raise LandingUnconfirmed("优惠活动页在计时中发生变化。")
        if time.monotonic() >= deadline:
            if page == "promo_travel" and not is_travel_promo(phone.frame(), trace):
                raise LandingUnconfirmed("计时结束时无法确认境外酒店活动页。")
            if page == "promo_rank" and not is_ranked_promo(phone.frame(), trace):
                raise LandingUnconfirmed("计时结束时无法确认活动榜单。")
            if page == "promo_lowprice" and not is_lowprice_promo(phone.frame(), vision):
                raise LandingUnconfirmed("计时结束时无法确认低价好物页。")
            if page == "promo_store" and (
                not is_store_detail(phone.frame(), trace, lower_tabs=True)
                or phone.foreground_component() != [MGAME, MRN_BASE_ACTIVITY]
            ):
                raise LandingUnconfirmed("计时结束时无法确认优惠活动店铺页。")
            if page == "promo_live":
                close_promo_live(phone, vision, trace)
            elif page == "promo_farm":
                close = vision.match(phone.frame(), "promo_farm_exit", (918, 61, 1034, 142))
                if close is None:
                    raise Stop("未确认养鸡活动的退出按钮。")
                phone.tap(center(close))
                trace.record("promo_farm_closed", point=center(close))
            else:
                phone.back()
            return
        time.sleep(0.7)


def dismiss_reward(phone, vision, trace):
    image = phone.frame()
    state, box = vision.identify(image)
    if state == "reward":
        close = vision.match(image, "reward_close", (110, 1490, 512, 1640), 0.87)
    elif state == "reward_final":
        close = vision.match(image, "reward_final", (390, 1525, 690, 1670))
    else:
        return None, (image, state, box)
    if close is None:
        raise Stop("无法确认奖励弹窗的关闭按钮。")
    phone.tap(center(close))
    trace.record("reward_dismissed")
    page = wait_for_page(phone, vision, {"coins", "list", "task", "task_unavailable"})
    return state, page


def recover_ad_round(phone, vision, trace, failure):
    trace.record("ad_recovery", reason=str(failure))
    trace.snapshot(phone, "ad-recovery")
    package = phone.foreground()
    if package != MGAME:
        phone.return_to_mgame()
        if package == APP_JUMP_TARGETS["芒果TV"]:
            phone.close_mango_pip(trace)
    else:
        image = phone.frame()
        state, _ = observe(image, vision, trace)
        if state == "unknown" and not close_ad_webview(phone, vision, image, trace):
            phone.back()
    targets = {"coins", "profile", "list", "task", "task_unavailable", "ad", "reward", "reward_final"}
    try:
        page = wait_for_page(phone, vision, targets, timeout=6, trace=trace, settling=True)
    except LandingUnconfirmed:
        phone.recover_mgame_main(vision, trace)
        trace.snapshot(phone, "ad-recovered-main")
        return None, None
    image, state, _ = page
    trace.snapshot(phone, "ad-recovered-" + state, image=image)
    if state == "ad":
        dismiss_ad(phone, vision, trace)
        page = wait_for_page(phone, vision, targets - {"ad"}, timeout=6)
        image, state, _ = page
        if state in {"reward", "reward_final"}:
            trace.snapshot(phone, state, image=image)
    return (state, None) if state in {"reward", "reward_final"} else (None, page)


def finish_task(phone, vision, trace, *, allow_missing=False):
    dismissed, page = dismiss_reward(phone, vision, trace)
    if dismissed == "reward_final" and sum(task.badge == vision.task.badge for task in TASKS) == 1:
        trace.record("task_complete", task=vision.task.key, evidence="final_reward_dialog")
        trace.progress("Mgame已显示最后一轮结算，剩余 0 轮。")
        return
    frame = find_task(phone, vision, trace, allow_missing=allow_missing, page=page)
    if frame is None:
        trace.record("task_not_listed", task=vision.task.key)
        trace.progress(f"全列表未显示“{vision.task.name}”，跳过。")
        return
    progress = read_progress(frame, vision, trace, f"{vision.task.key}-start")
    done, total = progress
    trace.progress(f"{vision.task.name} 当前进度 {done}/{total}，剩余 {total - done} 轮。")
    for expected in range(done + 1, total + 1):
        round_start = frame
        last_round = expected == total
        before_count = timed_count(frame, trace, f"{vision.task.key}-{expected}-before") if last_round else None
        blocked_streak = 0
        restarted = False
        for attempt in range(4):
            try:
                reward, returned_page = browse_one(phone, vision, trace, frame, progress)
                blocked_streak = blocked_streak + 1 if reward is None else 0
            except (LandingUnconfirmed, ForegroundChanged, CaptureUnavailable) as exc:
                blocked_streak = 0
                reward, returned_page = recover_ad_round(phone, vision, trace, exc)
            if reward is not None:
                break
            frame = find_task(phone, vision, trace, allow_missing=last_round, page=returned_page)
            if frame is None:
                break
            refreshed = read_progress(frame, vision, trace, f"{vision.task.key}-retry-{expected}")
            if refreshed == (expected, total):
                progress = refreshed
                reward = "progress_confirmed"
                break
            if refreshed[1] == total and refreshed[0] > expected:
                raise LandingUnconfirmed(f"列表进度已超过本轮目标，重新读取当前段：{refreshed[0]}/{total}。")
            if refreshed != progress:
                raise Stop(f"广告关闭后进度异常变化：{refreshed[0]}/{refreshed[1]}。")
            if not restarted and attempt < 3 and (blocked_streak >= 2 or attempt == 1 and vision.task.key == "promo"):
                trace.record("browse_round_restarting", task=vision.task.key, completed=refreshed[0], total=total)
                restarted = True
                phone.restart_mgame(vision, trace)
                frame = find_task(phone, vision, trace, allow_missing=last_round)
                if frame is None:
                    break
                refreshed = read_progress(frame, vision, trace, f"{vision.task.key}-restart-{expected}")
                if refreshed == (expected, total):
                    progress = refreshed
                    reward = "progress_confirmed"
                    break
                if refreshed != progress:
                    raise Stop(f"重启后进度异常变化：{refreshed[0]}/{refreshed[1]}。")
        else:
            raise RoundUnsettled("本轮尝试四次后仍未核对到结算。")
        if reward == "progress_confirmed":
            trace.progress(f"恢复后已核对进度 {expected}/{total}。")
            continue
        if reward is not None:
            dismissed, page = dismiss_reward(phone, vision, trace)
            if reward == "reward_final" or dismissed == "reward_final":
                if not last_round:
                    raise Stop(f"Mgame已结束本组任务，上一轮进度为 {progress[0]}/{total}。")
                trace.progress(f"最后一轮已结算，任务达到 {total}/{total}。")
                break
            frame = find_task(phone, vision, trace, allow_missing=last_round, page=page)
        label = f"{vision.task.key}-after-{expected}"
        try:
            refreshed = read_progress(frame, vision, trace, label) if frame is not None else None
        except CountUnreadable:
            if reward is None:
                raise
            trace.record("round_progress_recapture", expected=expected, total=total)
            time.sleep(0.45)
            frame = find_task(phone, vision, trace, allow_missing=last_round)
            refreshed = read_progress(frame, vision, trace, f"{label}-fresh") if frame is not None else None
        if reward is not None and refreshed == progress:
            trace.record("round_progress_recheck", completed=progress[0], expected=expected, total=total)
            deadline = time.monotonic() + 4
            while refreshed == progress and time.monotonic() < deadline:
                time.sleep(0.6)
                frame = find_task(phone, vision, trace, allow_missing=last_round)
                if frame is None:
                    break
                refreshed = read_progress(frame, vision, trace, f"{label}-recheck")
            if frame is not None and refreshed == progress:
                prior_count = timed_count(round_start, trace, f"{label}-prior")
                current_count = timed_count(frame, trace, label)
                if prior_count == current_count:
                    raise LandingUnconfirmed("奖励弹窗关闭后，进度和领币次数均未增加，将重新核对当前阶段。")
                if prior_count is not None and current_count == prior_count + vision.task.reward:
                    trace.record("round_progress_list_refresh", expected=expected, total=total,
                                 before=prior_count, after=current_count)
                    phone.recover_mgame_main(vision, trace)
                    frame = find_task(phone, vision, trace, allow_missing=last_round)
                    refreshed = read_progress(frame, vision, trace, f"{label}-reopened") if frame is not None else None
                    if refreshed == progress:
                        raise RoundUnsettled(f"奖励已到账，重进列表后仍显示 {progress[0]}/{total}，等待进度同步。")
        if frame is None:
            after = phone.frame()
            after_count = timed_count(after, trace, f"{vision.task.key}-{expected}-after")
            if before_count is None or after_count != before_count + vision.task.reward:
                raise Stop("最后一轮任务移出列表，但未核对到对应的领币次数增加。")
            trace.snapshot(phone, "final-row-removed", image=after)
            trace.record("final_row_removed", task=vision.task.key, before=before_count, after=after_count)
            break
        progress = refreshed
        if progress != (expected, total):
            if progress[1] == total and progress[0] > expected:
                trace.record("round_progress_advanced", expected=expected, completed=progress[0], total=total)
                raise LandingUnconfirmed(f"列表进度已超过本轮目标，重新读取当前段：{progress[0]}/{total}。")
            raise Stop(f"预期进度 {expected}/{total}，实际 {progress[0]}/{progress[1]}。")
        trace.progress(f"已核对进度 {expected}/{total}。")
    trace.record("task_complete", task=vision.task.key, completed=total, total=total)
    trace.progress(f"{vision.task.name}已完成 {total}/{total}。")


def rule_positions(vision, image, name, region):
    template = vision.templates[name]
    gray = cv2.cvtColor(crop(image, region), cv2.COLOR_BGR2GRAY)
    scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
    rows = []
    for y, score in enumerate(scores.max(axis=1)):
        if score < 0.94:
            continue
        if rows and y - rows[-1][0] < 70:
            if score > rows[-1][1]:
                rows[-1] = (y, score)
        else:
            rows.append((y, score))
    return [y + region[1] for y, _ in rows]


def game60_rows(vision, image):
    for y in rule_positions(vision, image, "game60_rule", (184, 735, 455, 2345)):
        if y < 780:
            continue
        buttons = (853, y - 51, 1030, min(2349, y + 34))
        claim = vision.match(image, "game60_claim", buttons)
        go = vision.match(image, "go", buttons)
        if bool(claim) != bool(go):
            yield y, ("claim" if claim else "go"), (claim or go)


TIMED_SECONDS = {"browse10": 10, "play20": 20, "listen30": 30, "watch60": 60}
ELEPHANT_TASK = "小象超市专属福利"
TIMED_LABELS = {
    "browse10": "浏览 10 秒得闪电奖励",
    "play20": "玩 20 秒得闪电奖励",
    "listen30": "听小说 30 秒",
    "watch60": "看短剧 60 秒",
}
TIMED_PLAYERS = {
    "listen30": ("com.meituan.android.novel.library.page.reader.ReaderActivity",),
    "watch60": ("com.meituan.android.novel.library.page.video.stream.NovelVideoActivity",
                MGAME + ".msv.page.activity.MSVPageActivity"),
}
NOVEL_LIBRARY = "com.meituan.android.mrnx.container.MRNXStandardActivity"


def browse10_rows(vision, image, rule="browse10"):
    for y in rule_positions(vision, image, f"{rule}_rule", (182, 760, 420, 2345)):
        if y < 795 or y > 2310:
            continue
        if rule == "browse10" and vision.match(image, TASKS[2].title, (175, y - 84, 565, y - 4)):
            continue
        buttons = (840, y - 67, 1042, y + 34)
        claim = vision.match(image, "game60_claim", buttons)
        go = vision.match(image, "go", buttons)
        if bool(claim) != bool(go):
            yield y, ("claim" if claim else "go"), (claim or go)


def browse10_reward(image, y, vision, trace, rule="browse10"):
    left = 415 if rule == "browse10" else 382
    region = (left, y - 4, left + 70, y + 47)
    for reward, template in ((2, "browse10_plus_two"), (1, "timed_plus_one")):
        if template in vision.templates and vision.match(image, template, region, 0.96):
            return reward
    digits = crop(image, region)
    red = (digits[:, :, 2] > 188) & (digits[:, :, 1] < 135)
    binary = np.where(red, 0, 255).astype(np.uint8)
    points = cv2.findNonZero(255 - binary)
    if points is not None:
        x, top, width, height = cv2.boundingRect(points)
        amount = cv2.resize(binary[top:top + height, x:x + width], (60, 48), interpolation=cv2.INTER_NEAREST)
        three = vision.templates["timed_amount_three"]
        if cv2.matchTemplate(amount, three, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.92:
            return 3
    enlarged = cv2.resize(binary, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
    padded = cv2.copyMakeBorder(enlarged, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    value = re.sub(r"\s+", "", read_ocr(trace, padded, "browse10-reward.png", reuse=True))
    if not re.fullmatch(r"\+?[1-9]", value):
        raise Stop(f"无法核对小字中的浏览奖励：{value!r}。")
    return int(value.lstrip("+"))


def browse10_key(image, y):
    return crop(image, (43, y - 73, 620, y - 8))


def matches_browse10(image, y, icon):
    return cv2.matchTemplate(browse10_key(image, y), icon, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.94


def game_count(image, trace, tag):
    digits = crop(image, (90, 401, 160, 454))
    gray = cv2.cvtColor(digits, cv2.COLOR_BGR2GRAY)
    _, light = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY_INV)
    caption = cv2.cvtColor(crop(image, (610, 592, 731, 645)), cv2.COLOR_BGR2GRAY)
    _, caption = cv2.threshold(caption, 140, 255, cv2.THRESH_BINARY)
    line = np.concatenate((caption, np.full((53, 12), 255, np.uint8), light), axis=1)
    enlarged = cv2.resize(line, None, fx=2, fy=2)
    padded = cv2.copyMakeBorder(enlarged, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
    for attempt in range(3):
        value = read_ocr(trace, padded, f"game60-count-{tag}-{attempt}.png")
        match = re.search(r"(?<!\d)(\d{1,4})\s*$", value)
        if match:
            return int(match[1])
        padded = cv2.copyMakeBorder(padded, 8, 8, 12, 12, cv2.BORDER_CONSTANT, value=255)
    raise CountUnreadable("无法读取任务列表的领币次数。")


def count_digit_shapes(binary):
    mask = np.uint8(binary < 128)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    digits = sorted((x, y, width, height) for x, y, width, height, _ in boxes[1:] if height >= 45)
    if not 1 <= len(digits) <= 4 or any(x == 0 or x + width == binary.shape[1] for x, _, width, _ in digits):
        return []
    return [cv2.resize(binary[y:y + height, x:x + width], (28, 40), interpolation=cv2.INTER_NEAREST)
            for x, y, width, height in digits]


def recognize_timed_count(image):
    gray = cv2.cvtColor(crop(image, (84, 400, 180, 454)), cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 175, 255, cv2.THRESH_BINARY_INV)
    binary = cv2.resize(binary, None, fx=3, fy=3, interpolation=cv2.INTER_LINEAR)
    atlas = load_templates().get("count-digits")
    if atlas is None:
        return None
    references = np.stack(np.hsplit(atlas < 128, 10))
    value = []
    for digit in count_digit_shapes(binary):
        errors = np.mean(references != (digit < 128), axis=(1, 2))
        best, second = np.argsort(errors)[:2]
        if errors[best] > 0.14 or errors[second] - errors[best] < 0.06:
            return None
        value.append(str(best))
    return int("".join(value)) if value else None


def timed_count(image, trace, tag, *, alternate=False):
    if not alternate:
        value = recognize_timed_count(image)
        if value is not None:
            trace.record("reward_count_digits_matched", tag=tag, value=value)
            return value
    variants = [((85, 399, 166, 454), 2, 30, "-alternate")]
    if not alternate:
        variants.insert(0, ((87, 402, 160, 451), 3, 20, ""))
    for region, scale, margin, suffix in variants:
        gray = cv2.cvtColor(crop(image, region), cv2.COLOR_BGR2GRAY)
        _, binary = cv2.threshold(gray, 175, 255, cv2.THRESH_BINARY_INV)
        scaled = cv2.resize(binary, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        padded = cv2.copyMakeBorder(scaled, margin, margin, margin, margin, cv2.BORDER_CONSTANT, value=255)
        value = read_ocr(trace, padded, f"timed-count-{tag}{suffix}.png")
        if re.fullmatch(r"\d{1,4}", value):
            return int(value)
    return game_count(image, trace, tag)


def confirm_reward_count(capture, trace, tag, before, reward, timeout):
    expected = before + reward
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        attempt += 1
        image = capture()
        try:
            after = timed_count(image, trace, f"{tag}-{attempt}")
        except CountUnreadable:
            after = None
        if after is not None and after not in {before, expected}:
            try:
                alternate = timed_count(image, trace, f"{tag}-{attempt}-recheck", alternate=True)
            except CountUnreadable:
                alternate = None
            trace.record("reward_count_ocr_recheck", check=tag, attempt=attempt, observed=after, alternate=alternate)
            if alternate == expected:
                return image, alternate
        if after == expected:
            return image, after
        trace.record("reward_count_retry", check=tag, attempt=attempt, expected=expected, observed=after)
        if time.monotonic() >= deadline:
            raise RewardUnconfirmed(before, reward, after)
        time.sleep(0.5)


def game60_panel(phone, vision, trace):
    listing = {"list", "task", "task_unavailable"}
    rewards = {"reward", "reward_final"}
    entrance = {"profile", "coins"} | listing
    image, state = None, "unknown"
    main = MGAME_MAIN.split("/", 1)
    home_deadline = time.monotonic() + 4
    while phone.foreground_component() == main:
        image = phone.frame()
        state, _ = vision.identify(image)
        if state != "unknown" or phone.open_profile_from_main(image, trace):
            break
        if time.monotonic() >= home_deadline:
            raise LandingUnconfirmed("回到首页后未确认「我的」底栏入口。")
        time.sleep(0.5)
    if state not in entrance | rewards:
        image, state, _ = wait_for_page(phone, vision, entrance | rewards, timeout=15)
    if state in rewards:
        _, (image, state, _) = dismiss_reward(phone, vision, trace)
        if state not in entrance:
            image, state, _ = wait_for_page(phone, vision, entrance)
    if state == "profile":
        tap_verified(phone, vision, trace, "profile", next_states={"coins"})
        _, state, _ = wait_for_page(phone, vision, {"coins"})
    if state == "coins":
        tap_verified(phone, vision, trace, "coins", next_states=listing | rewards)
        image, state, _ = wait_for_page(phone, vision, listing | rewards)
        if state in rewards:
            _, (image, state, _) = dismiss_reward(phone, vision, trace)
            if state not in listing:
                image, _, _ = wait_for_page(phone, vision, listing)
    trace.record("game60_panel_open")
    return image


def scan_game60(phone, vision, image, state, title=None, *, rule=None, exclude=(), exclude_go=()):
    for down in (False, True):
        still = 0
        for _ in range(20):
            if state in {"claim", "either"} or down:
                rows = browse10_rows(vision, image, rule) if rule else game60_rows(vision, image)
                if rule:
                    rows = (row for row in rows if (title is None or matches_browse10(image, row[0], title))
                            and not any(matches_browse10(image, row[0], icon) for icon in exclude)
                            and (row[1] != "go" or not any(matches_browse10(image, row[0], icon) for icon in exclude_go)))
                else:
                    rows = (row for row in rows if title is None or matches_game60_title(image, row, title))
                if state == "either":
                    found = min(rows, key=lambda row: row[1] != "claim", default=None)
                else:
                    found = next((row for row in rows if row[1] == state), None)
                if found:
                    return image, found
            if down and vision.match(image, "list_end", (410, 1770, 716, 2320)):
                return image, None
            phone.scroll(down)
            time.sleep(0.4)
            next_image = phone.frame()
            if not vision.match(next_image, "panel", (270, 555, 800, 688)):
                raise Stop("扫描期间已离开加次数任务面板。")
            old = crop(image, (32, 705, 1045, 2320))
            new = crop(next_image, (32, 705, 1045, 2320))
            still = still + 1 if cv2.norm(old, new, cv2.NORM_L1) / new.size < 0.35 else 0
            image = next_image
            if still >= 2:
                if down:
                    raise Stop("列表停住，但未看到列表底部标志。")
                break
        else:
            raise Stop("扫描达到长度上限。")
    return image, None


def game60_ad_close(vision, image):
    # Match the foreground ad's close control, excluding the game's underlying X.
    return vision.match(image, "game60_ad_close", (786, 610, 948, 727), 0.92) or vision.match(
        image, "ad_close", (786, 610, 948, 727), 0.94
    )


def leave_game60_ad(phone, vision, trace):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component == [MGAME, GAME_ACTIVITY]:
            return
        if component == [MGAME, GAME_AD_COMPACT]:
            raise Stop("当前插屏的“关闭”实测会打开广告落地页，请手动退出插屏。")
        if component != [MGAME, GAME_AD]:
            raise Stop("广告画面已变化，未发送关闭点击。")
        image = phone.frame()
        button = game60_ad_close(vision, image)
        if button:
            if phone.foreground_component() != component:
                raise Stop("点击前广告已切换，未发送关闭点击。")
            save_image(trace.directory / "game60-ad-close.png", crop(image, button))
            phone.tap(center(button))
            trace.record("game60_ad_close_tap", point=center(button))
            break
        time.sleep(0.7)
    else:
        raise Stop("计时结束，未识别到插屏的关闭按钮或 X。请手动关闭。")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component == [MGAME, GAME_ACTIVITY]:
            trace.record("game60_ad_closed")
            return
        if component[0] not in (None, MGAME):
            raise Stop(f"关闭按钮跳转到 {component[0]}。请手动返回游戏。")
        time.sleep(0.5)
    raise Stop("点击关闭后未回到游戏。请手动返回。")


def play_game60(phone, vision, trace, seconds=GAME_WAIT_SECONDS, *, foreground=False):
    activities = ([MGAME, GAME_ACTIVITY],) if foreground else GAME_COMPONENTS
    deadline = time.monotonic() + 45
    while phone.foreground_component() not in activities:
        if time.monotonic() >= deadline:
            raise Stop("未能确认游戏打开。")
        time.sleep(0.5)

    trace.snapshot(phone, "game-open")
    if foreground:
        trace.record("game60_foreground_started", seconds=seconds)
        trace.progress(f"游戏前台补跑，等待 {seconds} 秒。")
        deadline = time.monotonic() + seconds
        while True:
            if phone.foreground_component() not in activities:
                raise LandingUnconfirmed("游戏前台补跑期间页面切换，未确认计时。")
            if time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        trace.record("game60_timer_elapsed", seconds=seconds, mode="foreground")
    else:
        launcher = phone.home()
        deadline = time.monotonic() + 5
        while phone.foreground() != launcher:
            if time.monotonic() >= deadline:
                raise Stop("按 Home 后未确认回到手机桌面。")
            time.sleep(0.4)
        trace.record("game60_background_started", seconds=seconds)
        deadline = time.monotonic() + seconds
        trace.snapshot(phone, "game-desktop")
        trace.progress(f"已回到手机桌面，等待 {seconds} 秒后切回Mgame。")
        time.sleep(max(0, deadline - time.monotonic()))
        trace.record("game60_timer_elapsed", seconds=seconds, mode="background")
        phone.return_to_mgame()
    try:
        image = return_game60_panel(phone, vision, trace)
    except DeviceDisconnected:
        raise
    except Stop as exc:
        trace.record("game60_recovery", reason=str(exc))
        trace.snapshot(phone, "game-restore")
        trace.progress("游戏页未能直接返回，重新进入「我的 → 领币页 → 加次数」。")
        phone.recover_mgame_main(vision, trace)
        image = game60_panel(phone, vision, trace)
    trace.snapshot(phone, "game-return", image=image)
    return image


def game60_exit_capsule(vision, image, minimum):
    region = (925, 25, 1079, 175)
    return (vision.match(image, "game60_exit_capsule", region, minimum)
            or vision.match(image, "game60_exit_capsule", region, minimum, white_mask=True))


def game60_coupon_close(vision, image):
    if vision.match(image, "game60_coupon_banner", (38, 118, 347, 225), 0.93):
        return vision.match(image, "game60_coupon_dismiss", (240, 397, 840, 523), 0.93)
    if vision.match(image, "game60_welcome_coupon_title", (280, 910, 790, 1060), 0.93):
        return vision.match(image, "game60_welcome_coupon_close", (460, 1825, 620, 2015), 0.93)
    return None


def return_game60_panel(phone, vision, trace):
    listing = {"list", "task", "task_unavailable"}
    main = MGAME_MAIN.split("/", 1)
    game = [MGAME, GAME_ACTIVITY]
    update_region = (140, 1020, 950, 1220)
    deadline = time.monotonic() + 18
    back_sent_at = None
    coupon_dismissed = False
    button = None
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component[0] == MGAME:
            try:
                image = phone.frame()
            except (CaptureUnavailable, ForegroundChanged):
                time.sleep(0.4)
                continue
            state, _ = vision.identify(image)
            if state in listing:
                trace.record("game60_return")
                return image
            if state in {"profile", "coins"}:
                return game60_panel(phone, vision, trace)
            if component == main:
                trace.record("game60_return_via_main")
                return game60_panel(phone, vision, trace)
            if component == [MGAME, GAME_AD_COMPACT]:
                raise Stop("切回后仍显示飞猪插屏。")
            if component == game and not coupon_dismissed:
                dismiss = game60_coupon_close(vision, image)
                if dismiss and phone.foreground_component() == game:
                    phone.tap(center(dismiss))
                    trace.snapshot(phone, "game-coupon-dismissed", image=image, component=game)
                    coupon_dismissed = True
                    back_sent_at = None
                    deadline = max(deadline, time.monotonic() + 6)
                    continue
            if component == game and (
                vision.match(image, "game60_update_required", update_region, 0.92)
                or vision.match(image, "game60_update_ready", update_region, 0.92)
                or vision.match(image, "game60_update_prompt", update_region, 0.92)
            ):
                raise Stop("游戏显示更新提示，改从Mgame主界面恢复。")
            if back_sent_at is None and component in GAME_COMPONENTS and phone.foreground_component() == component:
                phone.back()
                trace.record("game60_back", activity=component[1])
                back_sent_at = time.monotonic()
                deadline = min(deadline, back_sent_at + 6)
            elif component == game and back_sent_at is not None and time.monotonic() - back_sent_at >= 3:
                button = game60_exit_capsule(vision, image, 0.93)
                if button:
                    break
        time.sleep(0.5)

    # Some game containers and interstitials ignore Android Back.
    if button is None:
        component = phone.foreground_component()
        if component in GAME60_AD_COMPONENTS:
            leave_game60_ad(phone, vision, trace)
        if phone.foreground_component() != game:
            raise Stop("切回Mgame后未能返回游戏任务列表。")
        image = phone.frame()
        button = (vision.match(image, "game60_exit", (925, 25, 1079, 210), 0.88)
                  or game60_exit_capsule(vision, image, 0.90))
        if not button:
            raise Stop("未识别到小游戏的退出按钮。")
    if phone.foreground_component() != game:
        return game60_panel(phone, vision, trace)
    phone.tap(center(button))
    trace.record("game60_exit_tap", point=center(button))
    trace.snapshot(phone, "game-exit-control", image=image, component=game)
    image, _, _ = wait_for_page(phone, vision, listing, timeout=8)
    trace.record("game60_return")
    return image


def game60_title(image, y):
    return crop(image, (187, y - 68, 620, y - 10))


def matches_game60_title(image, row, title):
    return cv2.matchTemplate(game60_title(image, row[0]), title, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.91


def same_game60(image, candidates, title, action):
    matching = [
        row for row in candidates if row[1] == action
        and matches_game60_title(image, row, title)
    ]
    if len(matching) != 1:
        raise Stop("无法在新截图中确认同一游戏任务行。")
    return matching[0]


def finish_games(phone, vision, trace, *, foreground=False):
    seconds = GAME_FOREGROUND_RETRY_SECONDS if foreground else GAME_WAIT_SECONDS
    component = phone.foreground_component()
    if component in GAME_COMPONENTS:
        image = play_game60(phone, vision, trace, seconds=seconds, foreground=foreground)
    else:
        if component[0] != MGAME:
            phone.recover_mgame_main(vision, trace)
        image = game60_panel(phone, vision, trace)
    for index in range(20):
        image, row = scan_game60(phone, vision, image, "either")
        if row is None:
            trace.progress("已扫到列表底部，当前没有剩余的“玩60秒得 +3”游戏。")
            trace.record("game60_no_remaining")
            return
        if row[1] == "go":
            y, action, box = row
            selected = game60_title(image, y).copy()
            save_image(trace.directory / f"game60-title-{index}.png", selected)
            fresh = phone.frame()
            _, _, box = same_game60(fresh, game60_rows(vision, fresh), selected, "go")
            phone.tap(center(box))
            image = play_game60(phone, vision, trace, seconds=seconds, foreground=foreground)
            image, row = scan_game60(phone, vision, image, "claim" if foreground else "either", title=selected)
            if row is not None and row[1] == "go":
                trace.record("game60_settlement_recheck")
                time.sleep(5)
                image, row = scan_game60(phone, vision, phone.frame(), "either", title=selected)
                if row is not None and row[1] == "go":
                    trace.record("game60_foreground_retry")
                    fresh = phone.frame()
                    _, _, box = same_game60(fresh, game60_rows(vision, fresh), selected, "go")
                    phone.tap(center(box))
                    image = play_game60(phone, vision, trace, seconds=GAME_FOREGROUND_RETRY_SECONDS, foreground=True)
                    image, row = scan_game60(phone, vision, image, "claim", title=selected)
            if row is None:
                raise Stop("停留后没有看到“可领奖”，未确认游戏任务完成。")
        else:
            selected = game60_title(image, row[0]).copy()
        fresh = phone.frame()
        _, _, box = same_game60(fresh, game60_rows(vision, fresh), selected, "claim")
        before = timed_count(fresh, trace, f"game60-{index}-before")
        phone.tap(center(box))
        time.sleep(2)
        image, after = confirm_reward_count(phone.frame, trace, f"game60-{index}-after", before, 3, timeout=8)
        trace.record("game60_confirmed", before=before, after=after)
        trace.snapshot(phone, "game-reward", image=image)
        trace.progress(f"游戏奖励已到账 +3（{before} → {after}）。")
    raise Stop("达到单次执行上限。")


def is_store_detail(image, trace, *, lower_tabs=False):
    # Store headers wrap differently, moving the same navigation labels vertically.
    if lower_tabs:
        regions = (
            ((24, 1860, 700, 2035), "promo-store-tabs.png"),
            ((24, 1935, 700, 2035), "promo-store-tabs-narrow.png"),
            ((24, 1434, 700, 1538), "promo-store-tabs-upper.png"),
        )
        expected = ("团购", "技师", "评价", "更多推荐")
    else:
        regions = (((24, 1200, 710, 1500), "browse-store-tabs.png"),)
        expected = ("团购", "评价", "推荐")
    for region, filename in regions:
        tabs = crop(image, region)
        if np.mean(cv2.cvtColor(tabs, cv2.COLOR_BGR2GRAY) > 185) < 0.65:
            continue
        labels = re.sub(r"\s+", "", read_ocr(trace, tabs, filename, reuse=True))
        if all(label in labels for label in expected):
            return True
    return False


def close_share_dialog(phone, vision, trace, image):
    if not vision.match(image, "share_dialog", (370, 845, 724, 968), 0.88):
        return False
    close = vision.match(image, "share_close", (858, 825, 959, 930), 0.88)
    if close is None:
        raise Stop("检测到分享弹窗，未确认关闭按钮。")
    trace.snapshot(phone, "share-dialog", image=image)
    phone.tap(center(close))
    return True


def is_elephant_page(image, trace):
    title = read_ocr(trace, crop(image, (290, 120, 795, 215)), "elephant-page-title.png", reuse=True)
    return re.sub(r"\s+", "", title) in {ELEPHANT_TASK, "小象超市福利专区"}


def close_elephant_verification(phone, vision, trace):
    component = phone.foreground_component()
    if component[0] != MGAME or component[1] not in BROWSE_VERIFICATION_ACTIVITIES:
        raise VerificationRequired("验证页已变化，无法确认关闭键。")
    image = phone.frame()
    close = vision.match(image, "elephant_verification_close", (934, 665, 1020, 750), 0.94)
    if phone.foreground_component() != component:
        raise VerificationRequired("验证页已变化，未发送关闭点击。")
    trace.snapshot(phone, "elephant-before-close", image=image, component=component)
    if close is not None:
        phone.tap(center(close))
        trace.record("elephant_verification_close_tapped", point=center(close))
    phone.recover_mgame_main(vision, trace)
    return game60_panel(phone, vision, trace)


def browse10_landing(phone, vision, trace, *, elephant_only=False):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
            trace.snapshot(phone, "verification-required", component=component)
            trace.record("verification_required", activity=component[1])
            raise VerificationRequired("浏览任务要求在手机上完成验证，待人工处理后再继续。")
        if component[0] == MGAME:
            try:
                image = phone.frame()
            except (ForegroundChanged, CaptureUnavailable):
                time.sleep(0.5)
                continue
            if close_share_dialog(phone, vision, trace, image):
                raise LandingUnconfirmed("浏览按钮点击后出现分享浮层，已关闭。")
            monthly = not elephant_only and vision.match(image, "browse10_month", (52, 505, 540, 706))
            review = not elephant_only and component == [MGAME, PROMO_ACTIVITY] and vision.match(
                image, "browse10_review", (380, 122, 710, 216)
            )
            if elephant_only:
                body = image[245:1700:16, 80:1000:16]
                recognized = (component == [MGAME, PROMO_ACTIVITY] and is_elephant_page(image, trace)
                              and np.mean(body.min(axis=2) < 243) > 0.04)
            else:
                recognized = (
                    monthly or review or vision.identify(image)[0] == "promo_landing"
                    or (component == [MGAME, PROMO_GROUP]
                        and vision.match(image, "promo_group_home", (80, 115, 550, 210)))
                    or (component == [MGAME, MRN_BASE_ACTIVITY] and is_store_detail(image, trace))
                    or component == [MGAME, MGAME + ".msv.page.activity.MSVPageActivity"]
                    or (component == [MGAME, MSC_ACTIVITY]
                        and vision.match(image, "browse10_merchant", (398, 120, 690, 212)))
                    or (component == [MGAME, PROMO_WEBVIEW]
                        and vision.match(image, "browse10_wallet", (79, 120, 416, 212)))
                    or vision.match(image, "browse10_group", (80, 103, 287, 195))
                )
            if recognized:
                trace.record("browse10_landing", activity=component[1], seconds=12)
                deadline = time.monotonic() + 12
                trace.snapshot(phone, "browse-landing", image=image, component=component)
                time.sleep(max(0, deadline - time.monotonic()))
                if phone.foreground_component() != component:
                    raise Stop("浏览过程中页面已切换，未确认本轮。")
                if elephant_only and (not is_elephant_page(phone.frame(), trace) or phone.foreground_component() != component):
                    raise Stop("计时结束时未核对到小象超市福利页面。")
                if monthly:
                    leave_browse10_month(phone, vision, trace)
                else:
                    phone.back()
                    if review:
                        confirm_browse10_review_exit(phone, vision, trace)
                return game60_panel(phone, vision, trace)
        time.sleep(0.5)
    raise LandingUnconfirmed("未识别浏览任务打开的页面。")


def is_month_pay_home(image, vision):
    return bool(vision.match(image, "month_pay_home", (73, 160, 348, 270), 0.94))


def leave_browse10_month(phone, vision, trace):
    image = phone.frame()
    close = vision.match(image, "browse10_month_close", (965, 330, 1049, 418))
    if not (close and vision.match(image, "browse10_month", (52, 505, 540, 706))):
        raise Stop("未确认月付活动浮层的关闭按钮。")
    phone.tap(center(close))
    trace.record("browse10_month_closed")
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component == [MGAME, PROMO_WEBVIEW] or (
            component == [MGAME, MONTH_PAY_ACTIVITY] and is_month_pay_home(phone.frame(), vision)
            and phone.foreground_component() == component
        ):
            phone.back()
            trace.record("browse10_month_return", activity=component[1])
            return
        time.sleep(0.5)
    raise LandingUnconfirmed("关闭活动浮层后未确认返回入口。")


def browse10_review_exit_button(image, vision, trace):
    prompt_region = (330, 1092, 734, 1215)
    leave_region = (190, 1380, 495, 1480)
    dialog = vision.match(image, "browse10_review_prompt", prompt_region)
    button = vision.match(image, "browse10_review_leave", leave_region)
    if dialog and button:
        return button
    if not vision.match(image, "browse10_review", (380, 122, 710, 216)):
        return None
    title = read_ocr(trace, crop(image, prompt_region), "browse10-review-exit-title.png", reuse=True)
    title = re.sub(r"\s+", "", title)
    if title.rstrip("?？") != "确认要离开吗":
        return None
    label = read_ocr(trace, crop(image, leave_region), "browse10-review-exit-button.png", reuse=True)
    return leave_region if re.sub(r"\s+", "", label) == "确认离开" else None


def is_browse10_review_home(image, vision, trace):
    if vision.match(image, "browse10_review_home", (350, 1470, 730, 1720)):
        return True
    if not vision.match(image, "browse10_review", (380, 122, 710, 216)):
        return False
    text = read_ocr(trace, crop(image, (388, 1498, 704, 1589)), "browse10-review-home.png", reuse=True)
    return re.sub(r"\s+", "", text) == "开始评审"


def confirm_browse10_review_exit(phone, vision, trace, *, resume_image=None):
    activity = [MGAME, PROMO_ACTIVITY]
    if resume_image is not None:
        if phone.foreground_component() != activity:
            return
        if is_browse10_review_home(resume_image, vision, trace):
            if phone.foreground_component() == activity:
                phone.back()
            return
        if not browse10_review_exit_button(resume_image, vision, trace) and phone.foreground_component() == activity:
            phone.back()

    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if phone.foreground_component() != activity:
            return
        image = phone.frame()
        button = browse10_review_exit_button(image, vision, trace)
        if button and phone.foreground_component() == activity:
            phone.tap(center(button))
            trace.record("browse10_review_exit_confirmed")
            break
        time.sleep(0.5)
    else:
        raise LandingUnconfirmed("未确认评审团的离开按钮。")
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if phone.foreground_component() != activity:
            return
        if is_browse10_review_home(phone.frame(), vision, trace):
            if phone.foreground_component() == activity:
                phone.back()
            return
        time.sleep(0.5)
    raise LandingUnconfirmed("未确认评审团首页已加载。")


def timed_media(phone, vision, trace, rule):
    listening = rule == "listen30"
    players = [[MGAME, activity] for activity in TIMED_PLAYERS[rule]]
    deadline = time.monotonic() + 18
    while phone.foreground_component() not in players:
        if time.monotonic() >= deadline:
            raise LandingUnconfirmed("未识别计时任务的播放页面。")
        if listening and close_novel_ad(phone, vision, trace):
            continue
        time.sleep(0.5)
    if listening:
        start_novel_audio(phone, vision, trace)
    seconds = TIMED_SECONDS[rule] + 2
    trace.record("timed_media_started", rule=rule, seconds=seconds)
    deadline = time.monotonic() + seconds
    trace.snapshot(phone, rule + "-playing")
    trace.progress(f"已打开播放页，前台停留 {seconds} 秒。")
    while True:
        component = phone.foreground_component()
        if component not in players:
            trace.snapshot(phone, rule + "-interrupted", component=component)
            trace.record("timed_media_interrupted", rule=rule, component=component)
            raise LandingUnconfirmed("计时期间播放页离开前台，需重新确认本阶段。")
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    trace.record("timed_media_completed", rule=rule, seconds=seconds)
    phone.back()
    if listening:
        leave_novel_audio(phone, vision)
    leave_drama(phone)
    return game60_panel(phone, vision, trace)


def leave_drama(phone):
    for _ in range(3):
        time.sleep(1)
        package, activity = phone.foreground_component()
        if package != MGAME or activity not in TIMED_PLAYERS["watch60"]:
            return
        phone.back()


def close_novel_ad(phone, vision, trace):
    component = phone.foreground_component()
    if component != [MGAME, MGAME + ".msv.page.activity.MSVPageActivity"]:
        return False
    image = phone.frame()
    close = vision.match(image, "novel_ad_close", (956, 155, 1053, 268), 0.90)
    banner = vision.match(image, "novel_ad_banner", (70, 160, 570, 270), 0.88)
    if not (close and banner):
        return False
    if phone.foreground_component() != component:
        return False
    phone.tap(center(close))
    trace.snapshot(phone, "novel-ad-close-attempt", image=image, component=component)
    time.sleep(0.6)
    if phone.foreground_component() == component:
        after = phone.frame()
        if vision.match(after, "novel_ad_banner", (70, 160, 570, 270), 0.88):
            phone.back()
            trace.snapshot(phone, "novel-ad-back", image=after, component=component)
            time.sleep(0.6)
    return True


def start_novel_audio(phone, vision, trace):
    pause_region = (156, 1905, 243, 2027)
    audio_region = (798, 1880, 1045, 1982)
    ui_deadline = time.monotonic() + 16
    while time.monotonic() < ui_deadline:
        if close_novel_ad(phone, vision, trace):
            continue
        if phone.foreground_component() != [MGAME, TIMED_PLAYERS["listen30"][0]]:
            time.sleep(0.5)
            continue
        image = phone.frame()
        popup = vision.match(image, "listen30_popup", (133, 475, 845, 700))
        if popup:
            close = vision.match(image, "listen30_popup_close", (874, popup[1], 942, popup[3] + 20))
            if close is None:
                raise LandingUnconfirmed("已识别听书签到浮层，未确认关闭按钮。")
            if phone.foreground_component() != [MGAME, TIMED_PLAYERS["listen30"][0]]:
                raise LandingUnconfirmed("关闭听书签到浮层前页面已切换。")
            trace.snapshot(phone, "novel-popup-close-attempt", image=image)
            phone.tap(center(close))
            trace.record("novel_popup_close_tapped", point=center(close))
        elif vision.match(image, "listen30_pause", pause_region):
            trace.record("novel_playback_confirmed")
            return
        else:
            start = vision.match(image, "listen30_page_audio", audio_region)
            if start:
                phone.tap(center(start))
                break
            # Find an unobstructed paper patch near the center of the reader.
            for x, y in ((531, 1164), (531, 1040), (531, 1280), (531, 1400)):
                pixels = crop(image, (x - 18, y - 18, x + 18, y + 18)).astype(np.int16)
                if np.mean(np.max(np.abs(pixels - [196, 215, 220]), axis=2) < 22) >= 0.80:
                    phone.tap((x, y))
                    break
        time.sleep(0.75)
    else:
        raise LandingUnconfirmed("未确认听书控件，无法开始播放。")
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if vision.match(phone.frame(), "listen30_pause", pause_region):
            trace.record("novel_playback_confirmed")
            return
        time.sleep(0.5)
    raise LandingUnconfirmed("未确认小说开始播放。")


def leave_novel_audio(phone, vision):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        component = phone.foreground_component()
        if component == [MGAME, TIMED_PLAYERS["listen30"][0]] or component[0] is None:
            time.sleep(0.5)
            continue
        if component != [MGAME, NOVEL_LIBRARY]:
            return
        image = phone.frame()
        title = (82, 124, 351, 216)
        if vision.match(image, "listen30_library", title) or vision.match(image, "listen30_library_alt", title, 0.89):
            pause = vision.match(image, "listen30_library_pause", (612, 2083, 709, 2192))
            if pause:
                phone.tap(center(pause))
                time.sleep(0.4)
            phone.back()
            return
        if vision.match(image, "listen30_preview", (300, 1760, 778, 1910)):
            phone.back()
            time.sleep(1.2)
        else:
            time.sleep(0.5)
    raise Stop("未能确认小说章节预览或书库的返回入口。")


def finish_browse10(phone, vision, trace, rule="browse10", *, continue_after_verification=False,
                    pending_verification=None, elephant_only=False):
    if rule == "listen30":
        ad_seen = close_novel_ad(phone, vision, trace)
        if ad_seen and phone.foreground_component() == [MGAME, MGAME + ".msv.page.activity.MSVPageActivity"]:
            phone.recover_mgame_main(vision, trace)
    component = phone.foreground_component() if elephant_only or rule in TIMED_PLAYERS else None
    target = load_image(ASSETS / "browse10_elephant.png") if elephant_only else None
    pending = [] if pending_verification is None else pending_verification
    if elephant_only and component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
        pending.append(target)
        image = close_elephant_verification(phone, vision, trace)
    elif elephant_only and component == [MGAME, PROMO_ACTIVITY] and is_elephant_page(phone.frame(), trace):
        image = browse10_landing(phone, vision, trace, elephant_only=True)
    elif rule in TIMED_PLAYERS and component in [[MGAME, activity] for activity in TIMED_PLAYERS[rule]]:
        image = timed_media(phone, vision, trace, rule)
    else:
        if rule == "browse10":
            image = phone.frame()
            if (phone.foreground_component() == [MGAME, PROMO_ACTIVITY]
                    and vision.match(image, "browse10_review", (380, 122, 710, 216))):
                trace.snapshot(phone, "resume-review", image=image)
                confirm_browse10_review_exit(phone, vision, trace, resume_image=image)
            elif (not close_share_dialog(phone, vision, trace, image)
                and vision.identify(image)[0] == "unknown" and is_store_detail(image, trace)):
                trace.snapshot(phone, "resume-store", image=image)
                phone.back()
        if rule == "listen30" and component == [MGAME, NOVEL_LIBRARY]:
            leave_novel_audio(phone, vision)
            leave_drama(phone)
        image = game60_panel(phone, vision, trace)
    completed = []
    launch_failures = 0
    moved_attempts = 0
    for index in range(20):
        image, row = scan_game60(phone, vision, image, "either", title=target, rule=rule,
                                 exclude=completed, exclude_go=() if elephant_only else tuple(pending))
        if elephant_only and pending and (row is None or row[1] != "claim"):
            trace.snapshot(phone, "elephant-unclaimed", image=image)
            trace.record("elephant_unclaimed", action=row[1] if row else None)
            raise VerificationRequired(f"已返回任务列表，「{ELEPHANT_TASK}」的 +2 尚未可领取。")
        if row is None:
            if pending:
                trace.record("timed_verification_pending", rule=rule, confirmed=len(completed), pending=len(pending))
                raise VerificationRequired(f"本次完成 {len(completed)} 项，仍有 {len(pending)} 项需要在手机上验证。")
            if elephant_only:
                raise Stop(f"未找到可执行或可领奖的「{ELEPHANT_TASK}」浏览项。")
            trace.record("timed_no_remaining", rule=rule, confirmed=len(completed))
            trace.progress(f"已扫到列表底部，本次完成 {len(completed)} 项 {TIMED_SECONDS[rule]} 秒任务。")
            return
        y, action, _ = row
        pending_claim = None
        if action == "claim":
            pending_claim = next((i for i, saved in enumerate(pending) if matches_browse10(image, y, saved)), None)
        icon = browse10_key(image, y).copy()
        reward = browse10_reward(image, y, vision, trace, rule)
        if elephant_only and reward != 2:
            raise Stop(f"未核对到「{ELEPHANT_TASK}」的 +2 浏览奖励。")
        try:
            before = tap_browse10_row(phone, vision, trace, icon, action, reward, rule)
            if action == "go":
                if rule == "browse10":
                    image = browse10_landing(phone, vision, trace, elephant_only=elephant_only)
                elif rule == "play20":
                    image = play_game60(phone, vision, trace, seconds=22)
                else:
                    image = timed_media(phone, vision, trace, rule)
                image, row = scan_game60(phone, vision, image, "claim", title=icon, rule=rule)
                if row is None:
                    raise Stop("浏览后原任务未显示可领奖，未确认完成。")
                before = tap_browse10_row(phone, vision, trace, icon, "claim", reward, rule)
        except VerificationRequired:
            if rule != "browse10":
                raise
            pending.append(icon)
            filename = f"browse10-verification-row-{datetime.now():%H%M%S-%f}.png"
            save_image(trace.directory / filename, icon)
            trace.record("timed_verification_deferred", rule=rule, reward=reward, file=filename)
            if elephant_only:
                image = close_elephant_verification(phone, vision, trace)
                continue
            if not continue_after_verification:
                raise
            trace.progress("该浏览项需要人工验证，先核对同阶段其他任务。")
            phone.recover_mgame_main(vision, trace)
            image = game60_panel(phone, vision, trace)
            launch_failures = moved_attempts = 0
            continue
        except TaskRowMoved:
            moved_attempts += 1
            if moved_attempts >= 3:
                raise
            trace.snapshot(phone, "row-moved")
            image = game60_panel(phone, vision, trace)
            continue
        except LandingUnconfirmed as exc:
            launch_failures += 1
            if rule not in {"browse10", "listen30"} or launch_failures >= 3:
                raise
            recover_ad_round(phone, vision, trace, exc)
            image = game60_panel(phone, vision, trace)
            continue
        tag = f"{rule}-{index}-after"
        capture = partial(game60_panel, phone, vision, trace)
        try:
            image, after = confirm_reward_count(capture, trace, tag, before, reward, timeout=10)
        except RewardUnconfirmed as exc:
            if rule != "browse10" or exc.observed != before:
                raise
            try:
                tap_browse10_row(phone, vision, trace, icon, "claim", reward, rule, expected_count=before)
            except TaskRowMoved:
                image, after = confirm_reward_count(capture, trace, tag + "-refreshed", before, reward, timeout=2)
            else:
                trace.record("timed_claim_retried", rule=rule, before=before, reward=reward)
                image, after = confirm_reward_count(capture, trace, tag + "-retry", before, reward, timeout=10)
        completed.append(icon)
        if pending_claim is not None:
            del pending[pending_claim]
        launch_failures = 0
        moved_attempts = 0
        trace.record("timed_confirmed", rule=rule, before=before, after=after, reward=reward)
        trace.snapshot(phone, rule + "-reward", image=image)
        trace.progress(f"计时任务奖励已到账 +{reward}（{before} → {after}）。")
        if elephant_only:
            return
    raise Stop("达到浏览任务的单次执行上限。")


def tap_browse10_row(phone, vision, trace, icon, action, reward, rule="browse10", *, expected_count=None):
    image = phone.frame()
    rows = [row for row in browse10_rows(vision, image, rule)
            if row[1] == action and matches_browse10(image, row[0], icon)]
    if len(rows) != 1:
        raise TaskRowMoved("列表发生移动，未找到原任务行。")
    if browse10_reward(image, rows[0][0], vision, trace, rule) != reward:
        raise Stop("点击前未能核对同一浏览任务、按钮和奖励。")
    before = timed_count(image, trace, f"{rule}-before") if action == "claim" else None
    fresh = phone.frame()
    latest = [row for row in browse10_rows(vision, fresh, rule)
              if row[1] == action and matches_browse10(fresh, row[0], icon)]
    if len(latest) != 1:
        raise TaskRowMoved("列表仍在变化，未能确认任务按钮的位置。")
    y, _, button = latest[0]
    if expected_count is not None and (
        timed_count(fresh, trace, f"{rule}-retry-before") != expected_count
        or browse10_reward(fresh, y, vision, trace, rule) != reward
    ):
        raise TaskRowMoved("领币次数或原任务奖励已变化，重新核对到账。")
    phone.tap(center(button))
    trace.record("timed_tap", rule=rule, action=action, reward=reward, point=center(button))
    save_image(trace.directory / f"{rule}-{action}-row.png", crop(fresh, (35, y - 73, 1045, y + 45)))
    return before


def app_jump_title(image, vision):
    return vision.match(image, "app_jump_title", (175, 700, 620, 2320))


def find_app_jump_list(phone, vision, image):
    for down in (False, True):
        for _ in range(19):
            title = app_jump_title(image, vision)
            if title and title[1] <= 1580:
                return image, title
            if title or down:
                if vision.match(image, "list_end", (410, 1770, 716, 2320)):
                    return None
                phone.scroll(True)
            else:
                if vision.match(image, "list_top", (178, 700, 475, 1000)):
                    break
                phone.scroll(False)
            time.sleep(0.4)
            image = phone.frame()
            if not vision.match(image, "panel", (270, 555, 800, 688)):
                raise LandingUnconfirmed("扫描期间已离开加次数任务列表。")
    raise Stop("未能确认跳转登录 APP 的任务区域。")


def app_jump_progress(image, title, trace, *, reuse=True):
    left, top, right, bottom = title
    for filename, start in (("app-jump-progress.png", right), ("app-jump-progress-title.png", left)):
        values = read_progress_values(trace, crop(image, (start, top - 10, right + 160, bottom + 10)),
                                      filename, reuse=reuse)
        if len(values) == 1:
            return values[0]
        trace.ocr_samples.pop(filename, None)
    raise CountUnreadable("未识别到跳转登录 APP 的进度和任务总数。")


def app_jump_cards(image, title, vision, trace, *, reuse=True):
    top = title[1] + 108
    bottom = min(2320, title[1] + 715)
    left_names = crop(image, (290, top, 455, bottom))
    right_names = crop(image, (715, top, 880, bottom))
    divider = np.full((28, 165, 3), 255, dtype=np.uint8)
    labels = np.concatenate((left_names, divider, right_names), axis=0)
    labels = cv2.resize(labels, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    result = read_ocr(trace, labels, "app-jump-cards.png", layout=True, reuse=reuse)
    right_start = bottom - top + divider.shape[0]
    clipped_prefixes = {"百度极速版": "百度极速", "头条极速": "头条极"}
    cards = {}
    for line in json.loads(result):
        label = re.sub(r"\s+", "", line["text"]).casefold().replace("白度极速版", "百度极速版")
        name_label = label.removeprefix("去").removeprefix("跳转")
        y = round(line["box"][1] / 2)
        if y >= right_start:
            left, y = 876, y - right_start
        elif y < bottom - top:
            left = 454
        else:
            continue
        y += top
        for name, package in APP_JUMP_TARGETS.items():
            prefix = clipped_prefixes.get(name)
            if (name.casefold() not in label and not (prefix and name_label.startswith(prefix))
                    and not (name == "猫耳FM" and "猫fm" in label)):
                continue
            region = (left, y - 12, left + 160, min(y + 107, 2330))
            claim = vision.match(image, "app_jump_claim", region, 0.88, competing="app_jump_go")
            go = vision.match(image, "app_jump_go", region, 0.88, competing="app_jump_claim")
            if claim:
                pixels = crop(image, claim)
                orange = (pixels[:, :, 2] > 190) & (pixels[:, :, 1] < 160) & (pixels[:, :, 0] < 100)
                if np.mean(orange) > 0.18:
                    cards[package] = name, "claim", claim
            elif go:
                cards[package] = name, "go", go
    return cards


def visit_app_jump(phone, trace, package):
    deadline = time.monotonic() + 8
    opened = False
    since = None
    elapsed = False
    shuqi_vision = Vision() if package == APP_JUMP_TARGETS["书旗小说"] else None
    waiting_for_startup = False
    image = None
    while time.monotonic() < deadline:
        foreground = phone.foreground()
        if foreground == APP_LOCK:
            trace.record("app_jump_app_lock", package=package)
            if trace.allow_app_launch:
                names = {name: target for name, target in APP_JUMP_TARGETS.items() if target == package}
                if package == APP_JUMP_TARGETS["头条极速"]:
                    names.update({"今日头条极速版": package, "头条极速版": package})
                target = respond_to_app_start_prompt(phone, trace, launch_targets=names)
                if target:
                    foreground = wait_for_landing_unlock(phone, trace, {target}, 8, announce=False)
            if foreground == APP_LOCK:
                if dismiss_app_start_prompt(phone, trace):
                    return False
                break
        now = time.monotonic()
        if foreground == package:
            if since is None:
                since = now
            if not opened:
                opened = True
                deadline = now + 2 * APP_JUMP_WAIT_SECONDS + (20 if shuqi_vision else 5)
                trace.record("app_jump_opened", package=package)
            if shuqi_vision and (waiting_for_startup or now - since >= APP_JUMP_WAIT_SECONDS):
                image = phone.capture()
                body = image[190:2160:16, 80:1000:16]
                blank = np.mean(np.max(body, axis=2) < 20) >= 0.98
                if blank or shuqi_vision.match(image, "app_jump_shuqi_startup", (322, 2045, 756, 2240), 0.91):
                    if not waiting_for_startup:
                        trace.snapshot(phone, "app-jump-startup-blank" if blank else "app-jump-startup-ad", image=image)
                        trace.record("app_jump_waiting_for_startup", package=package)
                    waiting_for_startup = True
                    time.sleep(0.55)
                    continue
                if waiting_for_startup:
                    waiting_for_startup = False
                    since = time.monotonic()
                    continue
            if now - since >= APP_JUMP_WAIT_SECONDS:
                elapsed = True
                trace.record("app_jump_visit_elapsed", package=package, seconds=APP_JUMP_WAIT_SECONDS)
                trace.snapshot(phone, "app-jump-after-wait", image=image)
                if phone.foreground() != package:
                    break
                phone.adb_call("shell", "input", "keyevent", "KEYCODE_BACK")
                return_deadline = time.monotonic() + 2
                while time.monotonic() < return_deadline:
                    if phone.foreground() == MGAME:
                        trace.record("app_jump_returned_by_back", package=package)
                        return True
                    time.sleep(0.35)
                break
        elif since is not None:
            since = None
            trace.record("app_jump_visit_interrupted", package=package, foreground=foreground)
        time.sleep(0.35)
    else:
        trace.record("app_jump_visit_unconfirmed", package=package, opened=opened)
    if phone.foreground() != MGAME:
        phone.return_to_mgame()
    return elapsed


def finish_app_jump(phone, vision, trace, attempted):
    installed = set(phone.adb_call("shell", "pm", "list", "packages").decode().splitlines())
    previous = None
    task_total = None
    pending = None
    visited = False
    for _ in range(2 * len(APP_JUMP_TARGETS) + 1):
        for refresh in range(3):
            image = game60_panel(phone, vision, trace)
            result = find_app_jump_list(phone, vision, image)
            if result is None:
                if previous is None:
                    trace.record("app_jump_not_listed")
                    trace.progress("当前列表未显示跳转登录 APP 的任务组。")
                    return
                raise Stop("跳转登录 APP 任务已移出列表，未核对最终进度。")
            image, title = result
            try:
                completed, total = app_jump_progress(image, title, trace)
            except CountUnreadable:
                trace.record("app_jump_progress_retry")
                image = phone.frame()
                title = app_jump_title(image, vision)
                if not vision.match(image, "panel", (270, 555, 800, 688)) or not title or title[1] > 1580:
                    raise LandingUnconfirmed("进度复拍时未能重新定位跳转登录 APP 任务组。")
                completed, total = app_jump_progress(image, title, trace, reuse=False)
                trace.record("app_jump_progress_recovered", completed=completed, total=total)
            if previous is None and refresh == 0:
                trace.snapshot(phone, "app-jump-start", image=image)
            if task_total is not None and total != task_total:
                image = phone.frame()
                title = app_jump_title(image, vision)
                if title is None:
                    raise LandingUnconfirmed("任务总数变化后未能重新定位跳转登录 APP 列表。")
                verified_completed, verified_total = app_jump_progress(image, title, trace, reuse=False)
                if total == verified_total:
                    trace.record("app_jump_total_changed", before=task_total, after=total, completed=verified_completed)
                elif verified_total == task_total:
                    trace.record("app_jump_total_recaptured", observed=total, confirmed=verified_total,
                                 completed=verified_completed)
                else:
                    raise CountUnreadable(f"跳转登录 APP 总数两次读数不一致：{total}、{verified_total}。")
                completed, total = verified_completed, verified_total
            task_total = total
            cards = app_jump_cards(image, title, vision, trace)
            claimable = any(action == "claim" for _, action, _ in cards.values())
            candidates = [(package, name, action) for package, (name, action, _) in cards.items()
                          if (package, action) not in attempted and (completed < total or action == "claim")]
            if candidates or (completed == total and not claimable) or pending is None or refresh == 2:
                break
            trace.record("app_jump_settlement_wait", package=pending, progress=completed)
            time.sleep(1.5)
        if previous is not None and completed < previous:
            raise Stop(f"跳转登录 APP 进度异常回退：{previous}/{total} → {completed}/{total}。")
        if pending is not None:
            trace.record("app_jump_result", package=pending, before=previous, after=completed)
        trace.record("app_jump_progress", completed=completed, total=total)
        if completed == total and not claimable:
            trace.progress(f"跳转登录 APP 任务已核对完成 {completed}/{total}。")
            return
        if not candidates:
            if claimable:
                message = f"跳转登录 APP 已核对到 {completed}/{total}，仍有可领取奖励未结算。"
            else:
                message = f"跳转登录 APP 已核对到 {completed}/{total}，当前没有可继续的已识别入口。"
            if visited:
                raise RoundUnsettled(message)
            raise Stop(message)
        package, name, action = min(candidates, key=lambda card: card[2] != "claim")
        previous, pending = completed, package
        if action == "go" and f"package:{package}" not in installed:
            attempted.add((package, action))
            trace.record("app_jump_missing_app", package=package)
            continue
        fresh = phone.frame()
        fresh_title = app_jump_title(fresh, vision)
        if not fresh_title:
            raise LandingUnconfirmed("点击前跳转登录 APP 的任务组已离开当前画面。")
        verified = app_jump_cards(fresh, fresh_title, vision, trace).get(package)
        if not verified or verified[1] != action:
            trace.record("app_jump_card_retry", package=package, action=action)
            fresh = phone.frame()
            fresh_title = app_jump_title(fresh, vision)
            if not fresh_title or not vision.match(fresh, "panel", (270, 555, 800, 688)):
                raise LandingUnconfirmed("入口复拍时未能重新定位跳转登录 APP 任务组。")
            verified = app_jump_cards(fresh, fresh_title, vision, trace, reuse=False).get(package)
            if not verified or verified[1] != action:
                raise LandingUnconfirmed(f"点击前未能重新确认{name}的入口状态。")
            trace.record("app_jump_card_recovered", package=package, action=action)
        box = verified[2]
        trace.progress(f"跳转登录 APP {completed}/{total} · {name}")
        phone.tap(center(box))
        trace.record("app_jump_tap", package=package, action=action, point=center(box))
        if action == "go" and visit_app_jump(phone, trace, package):
            visited = True
        attempted.add((package, action))
        time.sleep(1)
    raise Stop("跳转登录 APP 达到单次执行上限。")


def run_stages(phone, trace, task_key, visions, settled, *, foreground_games=False):
    stages = [(vision.task.key, vision.task.name, vision) for vision in visions]
    if task_key in {"all", "games"}:
        stages.append(("games", "玩 60 秒得 +3", Vision()))
    for rule, label in TIMED_LABELS.items():
        if task_key in {"all", rule} or (task_key == "timed" and rule != "browse10"):
            stages.append((rule, label, Vision(TASKS[2])))
    if task_key == "appjump":
        stages.append(("appjump", "跳转登录 APP 领奖励", Vision()))
    if task_key == "elephant":
        stages.append(("elephant", f"{ELEPHANT_TASK}浏览 +2", Vision(TASKS[2])))

    deferred_browsing = set()
    unsettled_browsing = []
    deferred_verification = False
    pending_browse_verification = []
    app_jump_attempted = set()
    for number, (key, label, vision) in enumerate(stages, start=1):
        trace.stage = key
        started = time.monotonic()
        trace.progress(f"[{number}/{len(stages)}] {label}")
        trace.record("stage_started", stage=key, number=number, total=len(stages))
        trace.snapshot(phone, "stage-start")
        recoveries = 0
        deferred = False
        app_jump_restarted = False
        if key not in settled:
            for attempt in range(3):
                try:
                    if key == "games":
                        finish_games(phone, vision, trace, foreground=foreground_games)
                    elif key == "appjump":
                        finish_app_jump(phone, vision, trace, app_jump_attempted)
                    elif key == "elephant":
                        finish_browse10(phone, vision, trace, elephant_only=True,
                                        pending_verification=pending_browse_verification)
                    elif key in TIMED_SECONDS:
                        finish_browse10(
                            phone, vision, trace, key,
                            continue_after_verification=key == "browse10" and deferred_verification,
                            pending_verification=pending_browse_verification if key == "browse10" else None,
                        )
                    else:
                        finish_task(phone, vision, trace, allow_missing=key not in deferred_browsing)
                    break
                except VerificationRequired as exc:
                    if task_key != "all" or key != "browse10" or deferred_verification:
                        trace.record("stage_unsettled", reason=str(exc), elapsed_seconds=round(time.monotonic() - started, 1))
                        raise
                    deferred_verification = deferred = True
                    stages.append((key, label, vision))
                    trace.record("stage_deferred", reason=str(exc), elapsed_seconds=round(time.monotonic() - started, 1))
                    trace.progress("浏览任务需要人工验证，已记录该项。先完成后续阶段，再核对其他浏览任务。")
                    phone.recover_mgame_main(vision, trace)
                    break
                except RewardUnconfirmed as exc:
                    trace.record("stage_unsettled", reason=str(exc), elapsed_seconds=round(time.monotonic() - started, 1))
                    raise
                except RoundUnsettled as exc:
                    if key == "appjump" and not app_jump_restarted and attempt < 2:
                        app_jump_restarted = True
                        recoveries += 1
                        trace.record("app_jump_restart_mgame", reason=str(exc))
                        trace.progress("跳转奖励暂未刷新，重开美团后重新核对。")
                        phone.restart_mgame(vision, trace)
                        retryable = {entry for entry in app_jump_attempted if entry[1] == "go"}
                        app_jump_attempted.difference_update(retryable)
                        if retryable:
                            trace.record("app_jump_visit_retry_enabled", packages=sorted(package for package, _ in retryable))
                        continue
                    if task_key != "all" or key not in {task.key for task in TASKS}:
                        raise
                    if key in deferred_browsing:
                        unsettled_browsing.append(label)
                        deferred = True
                        trace.record("stage_unsettled", reason=str(exc), elapsed_seconds=round(time.monotonic() - started, 1))
                        trace.snapshot(phone, "stage-unsettled")
                        break
                    deferred_browsing.add(key)
                    deferred = True
                    stages.append((key, label, vision))
                    trace.record("stage_deferred", reason=str(exc), elapsed_seconds=round(time.monotonic() - started, 1))
                    trace.progress(f"{label}暂未结算，先完成后续阶段，最后再补试。")
                    break
                except (ForegroundChanged, CaptureUnavailable, LandingUnconfirmed, CountUnreadable, DeviceDisconnected) as exc:
                    if isinstance(exc, LandingUnconfirmed):
                        component = phone.foreground_component()
                        if component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
                            reason = "任务列表要求验证，已记录待办。"
                            trace.record("verification_required", activity=component[1])
                            trace.record("stage_unsettled", reason=reason,
                                         elapsed_seconds=round(time.monotonic() - started, 1))
                            raise VerificationRequired(reason) from exc
                    if attempt == 2:
                        raise
                    recoveries += 1
                    trace.record("stage_recovery", attempt=attempt + 1, reason=str(exc))
                    if isinstance(exc, DeviceDisconnected):
                        disconnected_at = time.monotonic()
                        trace.record("usb_reconnect_wait", timeout_seconds=USB_RECONNECT_SECONDS)
                        print("USB 调试连接中断。请重新连接并解锁原手机，程序最多等待 8 分钟，恢复后自动继续。", flush=True)
                        phone.wait_for_usb()
                        trace.record("usb_reconnected", elapsed_seconds=round(time.monotonic() - disconnected_at, 1))
                    trace.snapshot(phone, "stage-recovery")
                    phone.recover_mgame_main(vision, trace)
        if deferred:
            continue
        trace.snapshot(phone, "stage-end")
        trace.record("stage_finished", stage=key, recoveries=recoveries,
                     elapsed_seconds=round(time.monotonic() - started, 1))
    trace.stage = None
    if unsettled_browsing:
        raise RoundUnsettled(f"补扫后仍未结算：{'、'.join(unsettled_browsing)}。")
    if task_key == "all":
        trace.record("all_stages_finished")
        trace.progress("自动加次数任务各阶段已处理完毕，请以每项结算和跳过提示为准。")


def is_game_center(image, trace):
    text = read_ocr(trace, crop(image, (0, 105, 750, 1160)), "resume-game-center.png")
    labels = re.sub(r"\s+", "", text)
    return all(label in labels for label in GAME_CENTER_LABELS)


def is_exchange_store(image, trace):
    text = read_ocr(trace, crop(image, (22, 145, 1055, 590)), "resume-exchange-store.png")
    labels = re.sub(r"\s+", "", text)
    return all(label in labels for label in ("兑换记录", "我能兑换的", "价格排序"))


def resume_browsing(phone, trace):
    component = phone.foreground_component()
    package = component[0]
    if component in (WECHAT_AD, MARKET_AD_CARD, BROWSE_NOVEL_AD) or package in LANDING_APPS | GOODS_EXTERNAL_APPS | PROMO_EXTERNAL_APPS | {APP_LOCK}:
        trace.snapshot(phone, "resume-external")
        if component != APP_START_PROMPT or not dismiss_app_start_prompt(phone, trace):
            phone.return_to_mgame()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and phone.foreground() != MGAME:
            time.sleep(0.4)
    image = phone.frame()
    vision = Vision()
    if package == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
        close = vision.match(image, "elephant_verification_close", (880, 655, 1030, 976), 0.94)
        if phone.foreground_component() != component:
            raise VerificationRequired("验证页已变化，请重新核对当前画面。")
        trace.snapshot(phone, "resume-verification", image=image, component=component)
        if close:
            phone.tap(center(close))
        else:
            phone.back()
        trace.record("resume_verification_dismissed", activity=component[1], control="close" if close else "back")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            time.sleep(0.4)
            current = phone.foreground_component()
            image = phone.frame()
            if current[0] == MGAME and (current[1] not in BROWSE_VERIFICATION_ACTIVITIES
                                      or vision.identify(image)[0] in {"profile", "coins", "list", "task", "task_unavailable"}):
                return image
        raise VerificationRequired("验证提示仍在显示，已记录待处理。")
    if component == [MGAME, PROMO_LIVE]:
        trace.snapshot(phone, "resume-live", image=image, component=component)
        close_promo_live(phone, vision, trace)
        return phone.frame()
    if vision.identify(image)[0] == "unknown":
        if close_share_dialog(phone, vision, trace, image) or close_ad_webview(phone, vision, image, trace):
            pass
        elif component == [MGAME, PROMO_WEBVIEW] and is_game_center(image, trace):
            trace.snapshot(phone, "resume-game-center", image=image, component=component)
            phone.recover_mgame_main(vision, trace)
        elif component == [MGAME, MSC_ACTIVITY] and is_exchange_store(image, trace):
            trace.snapshot(phone, "resume-exchange-store", image=image, component=component)
            phone.recover_mgame_main(vision, trace)
        elif component == [MGAME, MONTH_PAY_ACTIVITY] and is_month_pay_home(image, vision):
            trace.snapshot(phone, "resume-month-pay", image=image, component=component)
            if phone.foreground_component() == component:
                phone.back()
        elif is_ranked_promo(image, trace) or is_store_detail(image, trace):
            trace.snapshot(phone, "resume-in-app", image=image)
            phone.back()
        elif (component in GAME_COMPONENTS
              or component == [MGAME, NOVEL_LIBRARY]
              or (package == MGAME and any(component[1] in group for group in TIMED_PLAYERS.values()))):
            trace.snapshot(phone, "resume-player", image=image)
            phone.recover_mgame_main(vision, trace)
        else:
            return image
        time.sleep(0.8)
        image = phone.frame()
    return image


def open_game_center(phone, trace):
    component = phone.foreground_component()
    if component == APP_START_PROMPT or (component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES):
        resume_browsing(phone, trace)
    vision = Vision()
    center_component = [MGAME, PROMO_WEBVIEW]
    link_tapped = False
    prompt_tapped = False
    verification_closed = False
    for step in range(8):
        image = phone.frame()
        component = phone.foreground_component()
        trace.snapshot(phone, "game-center-navigation", image=image, component=component)
        if component[0] == MGAME and component[1] in BROWSE_VERIFICATION_ACTIVITIES:
            if link_tapped or verification_closed:
                raise VerificationRequired("游戏中心导航遇到验证，需先在手机上处理。")
            resume_browsing(phone, trace)
            verification_closed = True
            continue
        shortcut_visible = component == center_component and vision.match(
            image, "game_center_shortcut_title", (55, 1275, 540, 1415), 0.93,
        )
        if shortcut_visible:
            close = vision.match(image, "game_center_shortcut_close", (916, 1150, 1045, 1265), 0.93)
            if close:
                if not prompt_tapped and phone.foreground_component() == center_component:
                    point = center(close)
                    phone.tap(point)
                    trace.record("game_center_desktop_prompt_tapped", point=point, control="close")
                    prompt_tapped = True
                time.sleep(0.8)
                continue
        result = read_ocr(trace, image, f"navigation-ocr-{step + 1}.png", layout=True)
        lines = [(re.sub(r"\s+", "", line["text"]), line["box"]) for line in json.loads(result)]
        text = "".join(label for label, _ in lines)
        if component == center_component and (shortcut_visible or re.search(r"桌面入[口囗]提示", text)):
            if prompt_tapped:
                time.sleep(0.8)
                continue
            close = vision.match(image, "game_center_shortcut_close_new", (905, 1260, 1018, 1405), 0.93)
            if close and phone.foreground_component() == center_component:
                point = center(close)
                phone.tap(point)
                trace.record("game_center_desktop_prompt_tapped", point=point, control="close")
                prompt_tapped = True
                time.sleep(0.8)
                continue
            dismiss = [box for label, box in lines if label == "不需要"]
            if not dismiss:
                region = (120, 2070, 510, 2210)
                button = crop(image, region)
                enlarged = cv2.resize(button, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
                result = read_ocr(trace, enlarged, f"navigation-shortcut-dismiss-{step + 1}.png", layout=True)
                for line in json.loads(result):
                    if re.sub(r"\s+", "", line["text"]) == "不需要":
                        left, top, right, bottom = line["box"]
                        dismiss.append((region[0] + left / 2, region[1] + top / 2,
                                        region[0] + right / 2, region[1] + bottom / 2))
            if len(dismiss) != 1:
                raise Stop("未确认桌面入口提示的关闭按钮。")
            if phone.foreground_component() != center_component:
                continue
            point = center(tuple(round(value) for value in dismiss[0]))
            phone.tap(point)
            trace.record("game_center_desktop_prompt_tapped", point=point)
            prompt_tapped = True
            time.sleep(0.8)
            continue
        if all(label in text for label in GAME_CENTER_LABELS):
            trace.record("game_center_ready")
            print("已确认打开游戏中心「玩游戏」首页。", flush=True)
            return
        if not text or link_tapped or prompt_tapped:
            time.sleep(1)
            continue
        links = [box for label, box in lines if label == "游戏中心"]
        if len(links) == 1:
            point = center(tuple(round(value) for value in links[0]))
            phone.tap(point)
            trace.record("game_center_link_tapped", point=point)
            link_tapped = True
        else:
            phone.back()
            trace.record("game_center_navigation_back", step=step)
        time.sleep(0.8)
    raise Stop("未确认游戏中心首页，请查看程序导航截图。")


def run_requested_tasks(phone, trace, task_key, visions, settled):
    if task_key != "daily":
        run_stages(phone, trace, task_key, visions, settled)
        return False

    pending = False
    started = time.monotonic()
    try:
        run_stages(phone, trace, "all", visions, settled)
    except (VerificationRequired, RewardUnconfirmed, RoundUnsettled) as exc:
        if trace.stage != "browse10" and not (isinstance(exc, RoundUnsettled) and trace.stage is None):
            raise
        pending = True
        trace.record("phase_pending", reason=str(exc))
        trace.snapshot(phone, "phase-pending")
        phone.recover_mgame_main(Vision(), trace)
        trace.stage = None
    trace.record("phase_transition", previous="all", next="appjump",
                 elapsed_seconds=round(time.monotonic() - started, 2))
    run_stages(phone, trace, "appjump", [], set())
    return pending






def open_profile_from_main(self, image, trace):
    main = MGAME_MAIN.split("/", 1)
    if self.foreground_component() != main:
        return False
    top = 2180
    raw = read_ocr(trace, image[top:2355], "recovery-home-tabs.png", layout=True, reuse=True)
    tabs = [(re.sub(r"\s+", "", line["text"]), line["box"]) for line in json.loads(raw)]
    profile = [box for label, box in tabs if label == "我的" and 880 < box[0] < 1030]
    if len(profile) != 1 or not any(label in {"推荐", "首页"} and box[0] < 180 for label, box in tabs):
        return False
    if self.foreground_component() != main:
        return False
    x, y = center(tuple(round(value) for value in profile[0]))
    self.tap((x, y + top))
    trace.record("recovery_profile_tab_tapped", point=(x, y + top))
    return True


def ocr_backend(trace, image, filename, layout):
    raise RuntimeError("OCR unavailable")

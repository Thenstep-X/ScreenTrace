from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections import Counter

log = logging.getLogger("ocr")

CJK = r"\u4e00-\u9fff"
CJK_RE = re.compile(rf"[{CJK}]+")
EN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#]{2,20}")

CN_STOP = set("""
我们 你们 他们 她们 它们 自己 这个 那个 这些 那些 这里 那里 一个 一些 一下 一种 一样 一直 一起
今天 明天 昨天 现在 已经 还是 就是 不是 没有 可以 可能 需要 应该 因为 所以 但是 而且 然后 如果
什么 怎么 为什么 或者 以及 关于 对于 通过 进行 相关 内容 时间 用户 我们 大家 东西 事情 地方
时候 这样 那样 这种 那种 目前 之后 之前 其中 其他 使用 打开 关闭 文件 编辑 查看 帮助 搜索 设置 登录 退出 保存 复制 粘贴 删除 添加 新建 下一页 上一页 首页
密码 账号 登录 注册 忘记 邮箱 验证 手机 二维码 扫码 支付 确认 取消 返回 提交 下载 上传
""".split())

EN_STOP = set("""
the and for you are not with this that from have will can all any use one two new old more
http https www com cn org net html php jsp aspx index home page pages view file edit help
search settings login logout sign next prev previous click here more info menu tool tools
window windows microsoft google chrome edge firefox github gitlab stackoverflow
""".split())

_state_lock = threading.Lock()
_worker = None


def _load_jieba():
    try:
        import jieba
        jieba.setLogLevel(60)
        jieba.initialize()
        return jieba
    except Exception as exc:
        log.warning("jieba 不可用，降级为 n-gram 关键词：%r", exc)
        return None


class _OcrWorker(threading.Thread):
    def __init__(self):
        super().__init__(name="ocr-worker", daemon=True)
        self.ready = threading.Event()
        self.available = False
        self.error = ""
        self.loop = None
        self.engine = None

    def run(self):
        try:
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.globalization import Language
        except Exception as exc:
            self.error = f"缺少 WinRT OCR 组件：{exc!r}"
            self.ready.set()
            return
        try:
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                for lang in OcrEngine.available_recognizer_languages:
                    if lang.language_tag.lower().startswith("zh"):
                        engine = OcrEngine.try_create_from_language(Language(lang.language_tag))
                        break
            if engine is None:
                self.error = "系统没有可用的 OCR 语言包"
                self.ready.set()
                return
            self.engine = engine
            self.available = True
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.ready.set()
            log.info("Windows OCR 引擎就绪：%s", engine.recognizer_language.language_tag)
            self.loop.run_forever()
        except Exception as exc:
            self.error = repr(exc)
            self.ready.set()
            log.exception("OCR 引擎初始化失败")

    async def _read(self, path: str):
        from winrt.windows.storage import StorageFile, FileAccessMode
        from winrt.windows.graphics.imaging import BitmapDecoder
        file = await StorageFile.get_file_from_path_async(path)
        stream = await file.open_async(FileAccessMode.READ)
        decoder = await BitmapDecoder.create_async(stream)
        bmp = await decoder.get_software_bitmap_async()
        result = await self.engine.recognize_async(bmp)
        return result.text or ""

    def submit(self, path: str, timeout: float) -> str:
        future = asyncio.run_coroutine_threadsafe(self._read(path), self.loop)
        return future.result(timeout)


def _get_worker():
    global _worker
    with _state_lock:
        if _worker is None:
            worker = _OcrWorker()
            worker.start()
            worker.ready.wait(20)
            _worker = worker
        return _worker


def status() -> dict:
    with _state_lock:
        worker = _worker
    if worker is None:
        return {"available": None, "error": "", "checked": False}
    return {"available": bool(worker.available), "error": worker.error, "checked": True}


def warmup(timeout: float = 20.0) -> dict:
    worker = _get_worker()
    worker.ready.wait(timeout)
    return status()


def extract_text(path: str, timeout: float = 25.0) -> str:
    worker = _get_worker()
    if not worker.available:
        return ""
    try:
        return clean_text(worker.submit(path, timeout))
    except Exception as exc:
        log.warning("OCR 失败：%r", exc)
        return ""


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = re.sub(rf"(?<=[{CJK}])\s+(?=[{CJK}])", "", text)
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:6000]


_JIEBA = None
_JIEBA_LOCK = threading.Lock()


def _tokens(text: str) -> list[str]:
    global _JIEBA
    tokens = []
    for word in EN_RE.findall(text):
        low = word.lower()
        if low not in EN_STOP and not any(ch.isdigit() for ch in low) and len(low) <= 16:
            tokens.append(low)
    with _JIEBA_LOCK:
        if _JIEBA is None:
            _JIEBA = _load_jieba() or False
        jieba = _JIEBA or None
    cjk_text = " ".join(CJK_RE.findall(text))
    if jieba:
        for token in jieba.cut(cjk_text):
            token = token.strip()
            if 2 <= len(token) <= 8 and CJK_RE.fullmatch(token) and token not in CN_STOP:
                tokens.append(token)
    else:
        for run in CJK_RE.findall(cjk_text):
            if 2 <= len(run) <= 6:
                if run not in CN_STOP:
                    tokens.append(run)
            else:
                for i in range(len(run) - 1):
                    gram = run[i:i + 2]
                    if gram not in CN_STOP:
                        tokens.append(gram)
    return tokens


def keywords_for(title: str, ocr_text: str, limit: int = 12) -> list[str]:
    title_counts = Counter(_tokens(title)) if title else Counter()
    ocr_counts = Counter(_tokens(ocr_text[:3000])) if ocr_text else Counter()
    counter = Counter()
    for word, count in title_counts.items():
        counter[word] += count * 4
    for word, count in ocr_counts.items():
        if count >= 2 or word in title_counts:
            counter[word] += count
    picked = []
    for word, count in counter.most_common(limit * 4):
        if any(word in existing or existing in word for existing in picked):
            continue
        picked.append(word)
        if len(picked) >= limit:
            break
    return picked
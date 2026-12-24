"""
تشخیص کلمات/عبارات نامناسب در متن فارسی (تابع اصلی: contains_prohibited_phrase) - مستقل از منبع فهرست کلمات
(که در دیتابیس، جدول ProhibitedPhrase، نگهداری و توسط Admin واقعی
مدیریت می‌شود؛ به app/models/feedback.py مراجعه کنید).

این ماژول Token-aware است، نه صرفاً substring-محور:
    - برای عبارات کوتاه/مبهم (مثلاً کلمات ۲-۳ حرفی که می‌توانند زیررشته
      تصادفی کلمات کاملاً بی‌ربط دیگر هم باشند)، فقط تطبیق کامل با یک
      توکن (کلمه مستقل، نه بخشی از یک کلمه دیگر) پذیرفته می‌شود.
    - تشخیص «شکل شکسته‌شده» (حروف جداشده با فاصله/علامت، مثل «ک ی ر»
      یا «ک.ی.ر») فقط برای کلمات نسبتاً بلندتر (۴+ حرف) فعال است - برای
      کلمات کوتاه، این حالت به‌شدت مستعد False Positive است.
    - عبارات چندکلمه‌ای (مثل «بی شرف») به‌صورت دنباله‌ای از توکن‌های
      متوالی بررسی می‌شوند، نه یک عبارت خام.

کارایی: هیچ حالت نوشتاری‌ای از پیش تولید/ذخیره نمی‌شود - برای هر پیام،
متن یک‌بار نرمال‌سازی و توکنایز می‌شود، و هر عبارت هم یک‌بار (در لحظه
بررسی) نرمال می‌شود؛ الگوهای Regex شکل‌شکسته هم فقط برای همان یک پیام،
در حافظه ساخته می‌شوند - نه برای کل فهرست از قبل.
"""
from __future__ import annotations

import re
import unicodedata

from app.core.persian_text_normalize import normalize_persian_fragment, token_matches

from app.core.persian_text_normalize import collapse_repeated_letters, normalize_persian_text, tokenize

# حداقل طول کلمه (بعد از نرمال‌سازی) برای فعال‌شدن تشخیص «شکل شکسته‌شده»
# (حروف جداشده با فاصله/علامت). مقدار ۳ است تا کلمات نامناسب رایج ۳ حرفی هم
# در شکل جداشده تشخیص داده شوند؛ محدودیت مرز کلمه و مجاز بودن فقط نویز غیرحرفی
# بین حروف، ریسک False Positive را در همین طول پایین نگه می‌دارد.
_MIN_LENGTH_FOR_BROKEN_FORM_DETECTION = 3


def _normalize_word(word: str) -> str:
    """ورودی: یک کلمه. خروجی: کلمه نرمال‌شده با حروف تکراری تقلیل‌یافته."""
    return collapse_repeated_letters(normalize_persian_text(word))


def _build_broken_form_pattern(normalized_word: str) -> re.Pattern[str]:
    """
    ورودی: کلمه نرمال‌شده. خروجی: Regex ای که بین هر حرفِ کلمه، هر مقدار نویز غیرحرفی (فاصله، نقطه،
    خط‌تیره، ...) را اختیاری می‌پذیرد - برای تشخیص «ک ی ر» یا «ک.ی.ر».
    \\W در حالت Unicode پایتون، حروف فارسی را «حرف» (نه نویز) در نظر
    می‌گیرد، پس این Regex هرگز با یک حرف فارسیِ دیگر به‌عنوان «نویز بین
    دو حرف» تطبیق پیدا نمی‌کند - فقط با فاصله/علائم نگارشی واقعی.
    """
    escaped_letters = [re.escape(ch) for ch in normalized_word]
    inner = r"[\W_]*".join(escaped_letters)  # نویز اختیاری بین هر دو حرف
    # (?<!\w) / (?!\w) : مرز کلمه از هر دو طرف - این‌طور شکل شکسته یک
    # کلمه کوتاه در وسط یک کلمه بلندتر و کاملاً بی‌ربط تشخیص داده نمی‌شود
    return re.compile(rf"(?<!\w){inner}(?!\w)")


def contains_prohibited_phrase(text: str, prohibited_phrases: list[str]) -> bool:
    """
    ورودی: متن پیام و فهرست عبارات ممنوع. خروجی: True اگر متن حاوی هرکدام از عبارات باشد،
    با در نظر گرفتن نویسه‌های عربی/فارسی معادل، نیم‌فاصله، کشیده، تکرار حروف، و فاصله/علامت بین حروف.
    """
    if not text or not prohibited_phrases:
        return False

    # متن فقط یک‌بار نرمال و توکنایز می‌شود
    normalized_text = normalize_persian_text(text)
    text_tokens = [collapse_repeated_letters(t) for t in tokenize(normalized_text)]
    # برای تشخیص شکل شکسته‌شده، به کل متنِ نرمال‌شده (نه فقط توکن‌ها) نیاز داریم
    collapsed_normalized_text = collapse_repeated_letters(normalized_text)

    # بررسی هر عبارت: ابتدا تطبیق دنباله توکن، سپس در صورت امکان شکل شکسته‌شده
    for phrase in prohibited_phrases:
        normalized_phrase = normalize_persian_text(phrase)
        phrase_tokens = [_normalize_word(t) for t in tokenize(normalized_phrase)]
        if not phrase_tokens:
            continue

        if _matches_as_token_sequence(text_tokens, phrase_tokens):
            return True

        # تشخیص شکل شکسته‌شده فقط برای عبارات تک‌کلمه‌ای و نسبتاً بلند
        if len(phrase_tokens) == 1 and len(phrase_tokens[0]) >= _MIN_LENGTH_FOR_BROKEN_FORM_DETECTION:
            pattern = _build_broken_form_pattern(phrase_tokens[0])
            if pattern.search(collapsed_normalized_text):
                return True

    return False


def _matches_as_token_sequence(text_tokens: list[str], phrase_tokens: list[str]) -> bool:
    """ورودی: توکن‌های متن و توکن‌های عبارت. خروجی: True اگر phrase_tokens به‌صورت دنباله متوالی دقیقاً در text_tokens ظاهر شود."""
    n, m = len(text_tokens), len(phrase_tokens)
    if m == 0 or m > n:
        return False
    # پنجره لغزان به طول m روی توکن‌های متن
    for start in range(n - m + 1):
        if text_tokens[start : start + m] == phrase_tokens:
            return True
    return False

class PhraseHighlights:
    """Map matches back to half-open Unicode code point offsets in the original text."""

    def __init__(self, phrases):
        self.by_first = {}
        self.patterns = {}
        for phrase in phrases:
            parts = tuple(_normalize_word(t) for t in tokenize(normalize_persian_text(phrase)))
            if not parts:
                continue
            self.by_first.setdefault(parts[0], set()).add(parts)
            if len(parts) == 1 and len(parts[0]) >= _MIN_LENGTH_FOR_BROKEN_FORM_DETECTION:
                self.patterns[parts[0]] = _build_broken_form_pattern(parts[0])

    @staticmethod
    def _index(text):
        # Keep combining characters with their base. Each collapsed character
        # remembers the whole original run, including stretched spellings.
        chars, starts, ends = [], [], []
        i = 0
        while i < len(text):
            start = i
            i += 1
            while i < len(text) and unicodedata.category(text[i]).startswith("M"):
                i += 1
            for ch in normalize_persian_fragment(text[start:i]):
                ch = " " if ch.isspace() else ch
                if chars and chars[-1] == ch:
                    ends[-1] = i
                else:
                    chars.append(ch)
                    starts.append(start)
                    ends.append(i)
        return "".join(chars), starts, ends

    def ranges(self, text):
        if not text or not self.by_first:
            return []
        normalized, starts, ends = self._index(text)
        matches = list(token_matches(normalized))
        words = tuple(m.group() for m in matches)
        found = set()
        for i, word in enumerate(words):
            for parts in self.by_first.get(word, ()):
                if words[i:i+len(parts)] == parts:
                    found.add((matches[i].start(), matches[i+len(parts)-1].end()))
        for pattern in self.patterns.values():
            found.update(m.span() for m in pattern.finditer(normalized))
        result = []
        for left, right in sorted(found):
            a, z = starts[left], ends[right-1]
            if result and result[-1][1] > a:
                result[-1] = (result[-1][0], max(result[-1][1], z))
            else:
                result.append((a, z))
        return result

    def mark_message(self, item):
        # Submission checks title and message together. A phrase may span both.
        title = item.title or ""
        offset = len(title) + 1
        ranges = self.ranges(title + " " + item.message)
        item.title_marks = [(a, min(z, len(title))) for a,z in ranges if a < len(title)]
        item.message_marks = [(max(a-offset, 0), z-offset) for a,z in ranges if z > offset]

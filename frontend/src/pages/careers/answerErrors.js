const fa = (n) => n.toLocaleString("fa-IR");
const digits = (s) => s.replace(/[۰-۹٠-٩]/g, c => String(c.charCodeAt(0) % 16)).replace("٫", ".");

const validNumber = /^-?\d{1,18}(\.\d{1,8})?$/;

export function numberText(field, value) {
  const text = digits(value.trim());
  if (!validNumber.test(text)) return value;
  return field.keep_leading_zeros === false ? text.replace(/^(-?)0+(?=\d)/, "$1") : text;
}

export function digitHint(field) {
  const { min_digits: min, max_digits: max } = field;
  if (min != null && max != null) {
    return min === max ? `دقیقاً ${fa(min)} رقم` : `بین ${fa(min)} تا ${fa(max)} رقم`;
  }
  if (min != null) return `حداقل ${fa(min)} رقم`;
  return max != null ? `حداکثر ${fa(max)} رقم` : "";
}

export function visible(field, answers) {
  const value = answers[field.when];
  return !field.when || (Array.isArray(value) ? value.includes(field.equals) : value === field.equals);
}

function message(f, value, answers) {
  if (value == null || value === "" || value === false || (Array.isArray(value) && !value.length)) {
    return f.required ? "تکمیل این فیلد الزامی است." : "";
  }
  if (f.type === "national_id") return /^\d{10}$/.test(digits(value)) ? "" : "کد ملی باید دقیقاً ۱۰ رقم باشد.";
  let measure;
  let unit;
  if (f.type === "pdf") {
    if (!/\.pdf$/i.test(value.name)) return "فایل رزومه را با فرمت PDF انتخاب کنید.";
    if (value.size > 3 * 1024 * 1024) return "حجم فایل باید حداکثر ۳ مگابایت باشد.";
  } else if (f.type === "number") {
    const number = numberText(f, value);
    if (!validNumber.test(number)) return "یک عدد معتبر وارد کنید.";
    if ((number.split(".")[1] || "").length > (f.decimals ?? 0)) {
      return f.decimals ? `حداکثر ${fa(f.decimals)} رقم اعشار وارد کنید.` : "یک عدد صحیح وارد کنید.";
    }
    const length = number.replace(/[-.]/g, "").length;
    if ((f.min_digits != null && length < f.min_digits) ||
        (f.max_digits != null && length > f.max_digits)) {
      return `${digitHint(f)} وارد کنید.`;
    }
    measure = Number(number);
  } else if (["text", "longtext", "digits"].includes(f.type)) {
    if (f.type === "digits" && !/^\d+$/.test(digits(value))) return "فقط رقم وارد کنید.";
    if (f.role === "mobile" && !/^09\d{9}$/.test(digits(value))) return "شماره همراه ۱۱ رقمی با ۰۹ شروع می‌شود.";
    measure = [...value].length;
    unit = "نویسه";
  } else if (f.type === "group" || f.type === "multi") {
    measure = value.length;
    unit = f.type === "group" ? "ردیف" : "گزینه";
  } else if (f.type === "date" && f.after && answers[f.after] > value) {
    return "تاریخ انتخابی باید برابر یا بعد از تاریخ مرجع باشد.";
  }
  if (f.allow_other && [value].flat().some(v => typeof v === "string" && v.trimEnd() === "سایر:")) {
    return "توضیح گزینهٔ سایر را وارد کنید.";
  }
  if (f.minimum != null && measure < f.minimum) {
    return unit ? `حداقل ${fa(f.minimum)} ${unit} لازم است.` : `عدد باید حداقل ${fa(f.minimum)} باشد.`;
  }
  if (f.maximum != null && measure > f.maximum) {
    return unit ? `حداکثر ${fa(f.maximum)} ${unit} مجاز است.` : `عدد باید حداکثر ${fa(f.maximum)} باشد.`;
  }
  return "";
}

export function answerErrors(fields, answers = {}, files = {}, prefix) {
  const errors = {};
  for (const f of fields.filter(field => visible(field, answers))) {
    const path = prefix + "." + f.key;
    const raw = f.type === "pdf" ? files[path] : answers[f.key];
    const error = message(f, typeof raw === "string" ? raw.trim() : raw, answers);
    if (error) errors[path] = error;
    if (f.type === "group" && Array.isArray(raw)) {
      raw.forEach((row, i) => Object.assign(errors, answerErrors(f.children, row, files, path + "." + i)));
    }
  }
  return errors;
}

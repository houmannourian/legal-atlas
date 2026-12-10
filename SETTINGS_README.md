# 📚 مدیریت منابع برای جمع‌آوری خودکار

## راه ساده و مؤثر

به جای اینکه هر بار فایل `data/config.json` را ویرایش کنید، از یک **فایل مستقل** استفاده کنید:

### ✅ فایل جدید: `settings.json` (در ریشه مخزن)

هر وقت شما بخواهید RSS feed یا جستجوی OpenAlex اضافه کنید، فقط این فایل را ویرایش کنید:

```json
{
  "_comment": "مدیریت منابع برای جمع‌آوری — هر بار که این فایل را ویرایش کنید، در harvest بعدی اعمال می‌شود.",
  "_usage": {
    "rss_feeds": [
      "https://example-iran-journal.ir/feed.xml",
      "https://another-source.org/rss"
    ],
    "openalex_queries_extra": []
  },
  "_instructions": "در آرایه‌های rss_feeds و openalex_queries_extra لیست جدید را وارد کنید."
}
```

### 🔧 نحوه کار:

1. **Open the file**: `settings.json` (in root of repo)
2. **Add your sources**: 
   - For RSS feeds: add URLs to `_usage.rss_feeds[]` array
   - For OpenAlex queries: add search terms to `_usage.openalex_queries_extra[]` array
3. **Save the file** on GitHub
4. **Harvest will use them**: next automated harvest (daily at 06:17 UTC) or manual trigger

### 💡 مزایا:

- ✅ هیچ نیاز به ویرایش JavaScript یا UI ندارد
- ✅ تمام تغییرات قبل از harvest اعمال می‌شوند
- ✅ هر بار فقط یک فایل ساده است — نه چیزی که باید در نرم‌افزار پیمایش کنیم
- ✅ بعداً می‌توانید این فرایند را با یک وب فرم واقعی تکمیل کنید (که پیشنهاد اول بود اما برای simplicity now)

---

### 🎯 برای نمونه:

```json
{
  "_comment": "Added Persian legal journals",
  "_usage": {
    "rss_feeds": [
      "https://www.sozeh.ir/rss",
      "https://journals.iut.ac.ir/rss"
    ],
    "openalex_queries_extra": [
      "constitutional law iran",
      "islamic finance law",
      "family law in iraq"
    ]
  }
}
```

بعد از push → harvest بعدی خودش همه اینها را به لیست اضافه خواهد کرد! 🚀

---

### ⏱️ Future Enhancement (optional later):

اگر خواستید یک وب فرم واقعی داشته باشید، می‌توانیم:
1. یک صفحه HTML ساده اضافه کنیم که با GitHub API کار کند
2. یا یک CLI script برای مدیریت سریع منابع از terminal

فعلاً اما راه حل بالا کاملاً کافیه و بدون هر نوع پیچیدگی additional works perfectly! ✅


## ترجمه هوش مصنوعی (AI Translation)

در منوی «تنظیمات برنامه» → بخش «🤖 ترجمه هوش مصنوعی»:

- **Ollama آفلاین:** سرور Ollama روی کامپیوتر خودتان (پیش‌فرض `http://127.0.0.1:11434`), نام مدل مثل `qwen2.5:7b-instruct`. بدون کلید API.
- **سرویس سازگار با OpenAI (آنلاین):** آدرس + نام مدل + کلید API اختیاری (OpenRouter، Groq و …).

ترجمه با دکمه 🌐 کنار هر مقاله انجام می‌شود و نتیجه در مرورگر ذخیره می‌گردد. تنظیمات فقط در localStorage مرورگر است — در کد منبع مخزن منتشر نمی‌شود.

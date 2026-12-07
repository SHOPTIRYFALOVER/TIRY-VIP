# TIRY-VIP
وب‌سایت رسمی TIRY VIP؛ خدمات، ثبت سفارش و پشتیبانی

<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#080d19">
  <title>TIRY VIP | فروشگاه خدمات شبکه‌های اجتماعی</title>
  <meta name="description" content="فروش خدمات تلگرام، اینستاگرام و روبیکا در TIRY VIP">
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Tahoma, Arial, sans-serif;
      background: #080d19;
      color: #f5f7ff;
      line-height: 2;
    }
    a { text-decoration: none; color: inherit; }
    .container { width: 92%; max-width: 1050px; margin: auto; }
    header {
      padding: 18px 0;
      border-bottom: 1px solid #26334b;
      background: #0c1424;
    }
    .nav {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .logo { font-size: 25px; font-weight: bold; color: #f6c94b; }
    .nav a { font-size: 13px; color: #d5dbea; }
    .hero {
      text-align: center;
      padding: 65px 15px 55px;
      background: radial-gradient(circle at top, #263d64, #080d19 68%);
    }
    .hero h1 { font-size: 34px; margin: 8px 0; }
    .hero h1 span { color: #f6c94b; }
    .hero p { color: #bdc8da; max-width: 600px; margin: 15px auto 25px; }
    .btn {
      display: inline-block;
      padding: 10px 20px;
      border-radius: 12px;
      background: #f2c64b;
      color: #101725;
      font-weight: bold;
      margin: 5px;
    }
    .btn.dark {
      background: #18263d;
      color: white;
      border: 1px solid #40516e;
    }
    section { padding: 35px 0; }
    .section-title { text-align: center; margin-bottom: 25px; }
    .section-title h2 { color: #f6c94b; margin-bottom: 5px; }
    .section-title p { color: #aebbd0; font-size: 13px; }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 15px;
    }
    .card {
      background: #111d31;
      border: 1px solid #293b59;
      border-radius: 17px;
      padding: 20px;
    }
    .card h3 { margin-top: 0; color: #f6c94b; }
    .card p { color: #b7c3d6; font-size: 13px; }
    .service {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      border-bottom: 1px solid #293b59;
      padding: 12px 0;
      font-size: 14px;
    }
    .service:last-child { border: 0; }
    .service span:last-child { color: #f6c94b; }
    .contact {
      text-align: center;
      background: #111d31;
      border: 1px solid #293b59;
      border-radius: 18px;
      padding: 25px 15px;
    }
    footer {
      text-align: center;
      padding: 25px 10px;
      color: #93a2ba;
      border-top: 1px solid #26334b;
      font-size: 12px;
    }
    @media(max-width:480px) {
      .hero h1 { font-size: 27px; }
      .nav { justify-content: center; }
    }
  </style>
</head>
<body>

<header>
  <div class="container nav">
    <div class="logo">💎 TIRY VIP</div>
    <nav>
      <a href="#services">خدمات</a> |
      <a href="#about">درباره ما</a> |
      <a href="#contact">پشتیبانی</a>
    </nav>
  </div>
</header>

<div class="hero">
  <div class="container">
    <h1>به دنیای <span>TIRY VIP</span> خوش آمدید</h1>
    <p>
      ارائه خدمات شبکه‌های اجتماعی؛
      تلگرام، اینستاگرام و روبیکا در یک فروشگاه.
    </p>
    <a class="btn" href="https://t.me/TIRYShopBot">📦 ثبت سفارش</a>
    <a class="btn dark" href="https://t.me/FALOVERTIRI1">عضویت در کانال</a>
  </div>
</div>

<section id="services">
  <div class="container">
    <div class="section-title">
      <h2>خدمات ما</h2>
      <p>خدمات موردنظر خود را انتخاب کنید</p>
    </div>

    <div class="grid">
      <div class="card">
        <h3>✈️ خدمات تلگرام</h3>
        <div class="service"><span>ممبر تلگرام</span><span>استعلام قیمت</span></div>
        <div class="service"><span>ممبر ایرانی</span><span>استعلام قیمت</span></div>
        <div class="service"><span>تبلیغات تلگرام</span><span>استعلام قیمت</span></div>
        <div class="service"><span>خدمات کانال</span><span>استعلام قیمت</span></div>
      </div>

      <div class="card">
        <h3>📸 خدمات اینستاگرام</h3>
        <div class="service"><span>فالوور</span><span>استعلام قیمت</span></div>
        <div class="service"><span>لایک</span><span>استعلام قیمت</span></div>
        <div class="service"><span>بازدید</span><span>استعلام قیمت</span></div>
        <div class="service"><span>خدمات پیج</span><span>استعلام قیمت</span></div>
      </div>

      <div class="card">
        <h3>🟣 خدمات روبیکا</h3>
        <div class="service"><span>ممبر روبیکا</span><span>استعلام قیمت</span></div>
        <div class="service"><span>فالوور روبیکا</span><span>استعلام قیمت</span></div>
        <div class="service"><span>تبلیغات</span><span>استعلام قیمت</span></div>
        <div class="service"><span>خدمات کانال</span><span>استعلام قیمت</span></div>
      </div>
    </div>
  </div>
</section>

<section id="about">
  <div class="container">
    <div class="section-title">
      <h2>چرا TIRY VIP؟</h2>
      <p>ثبت سفارش ساده و ارتباط مستقیم با پشتیبانی</p>
    </div>
    <div class="grid">
      <div class="card">
        <h3>📦 ثبت سفارش</h3>
        <p>سفارش خود را از طریق ربات فروشگاه ثبت کنید.</p>
      </div>
      <div class="card">
        <h3>🎧 پشتیبانی</h3>
        <p>برای پیگیری سفارش و دریافت راهنمایی با پشتیبانی در ارتباط باشید.</p>
      </div>
      <div class="card">
        <h3>💎 تنوع خدمات</h3>
        <p>خدمات تلگرام، اینستاگرام و روبیکا در یک مجموعه.</p>
      </div>
    </div>
  </div>
</section>

<section id="contact">
  <div class="container contact">
    <h2 style="color:#f6c94b">ارتباط با TIRY VIP</h2>
    <p>برای ثبت سفارش و دریافت اطلاعات بیشتر با ما در ارتباط باشید.</p>
    <a class="btn" href="https://t.me/TIRYShopBot">ربات ثبت سفارش</a>
    <a class="btn dark" href="https://t.me/MATMATI4">پشتیبانی تلگرام</a>
    <p>شماره تماس: 09902785793</p>
    <a href="https://t.me/FALOVERTIRI1">کانال TIRY VIP</a>
  </div>
</section>

<footer>
  © تمامی حقوق برای TIRY VIP محفوظ است.
  <br>
  طراحی و مدیریت فروشگاه TIRY VIP 💎
</footer>

</body>
</html>

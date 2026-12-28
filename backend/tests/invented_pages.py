"""Two invented menu pages, in English and in Hebrew, built like the pages real sites serve.

    invented_pages.menu('en') -> bytes        menu('he') -> bytes

Nothing in them is anybody's: the place, the dishes and the prices are made up. What is kept from real pages is the
shape a page builder writes: a long head full of styles and trackers, line ends of two kinds, a byte order mark in
the middle of the text, sections inside sections, a menu shown twice (wide and narrow), icons without words, frames
for browsers without scripts, a chat widget and a dialog after the footer. The one mistake that matters stands in the
head: a comment closed with a long dash, which runs on past the end of the head and the body tag to the next end of
a comment.
"""
from __future__ import annotations

DASH = '\u2014'                         # the long dash that does not close a comment (named by escape: plain text)
BOM = '\ufeff'
TAG_MANAGER = ("<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'start':\r\nnew Date().getTime(),event:'tag.js'});"
               "var f=d.getElementsByTagName(s)[0],\r\nj=d.createElement(s);j.async=true;j.src=\r\n'https://tags.example/"
               "tag.js?id='+i;f.parentNode.insertBefore(j,f);\r\n})(window,document,'script','dataLayer','TAG-0000');</script>\r\n")
NO_SCRIPT = ('<!-- Tag Manager (noscript) -->\r\n<noscript><iframe src="https://tags.example/ns.html?id=TAG-0000" height="0" '
             'width="0" style="display:none;visibility:hidden"></iframe></noscript>\r\n<!-- End Tag Manager (noscript) -->')

PAGES = {
    'en': {
        'dir': 'ltr', 'locale': 'en-US', 'title': 'Morning menu - The Paper Lantern (an invented cafe)',
        'nav': ['Morning menu', 'About', 'Find us', 'Large tables and events', 'Gift card'],
        'head': 'Morning menu', 'lead': 'Small plates for the table, and one warm dish for each guest',
        'hours': 'Every day, 08:00 - 11:30',
        'intro': ['The table is set before you sit down:', 'Bread from our own oven, butter, two jams and a bowl of olives.',
                  'Four small salads that change with the week, white cheese with herbs, smoked aubergine and pickled carrots.',
                  'Fresh orange or carrot juice, and coffee or tea as often as you like.', 'Then choose one warm dish:'],
        'dishes': [('Copper Pan Eggs', '64', 'Two eggs in a slow tomato and pepper sauce, with a spoon of thick yoghurt'),
                   ('Green Omelette', '58', 'Three eggs, spinach, leek and young cheese'),
                   ('Lantern Toast', '52', 'Sourdough, soft cheese, roasted pears'),
                   ('Oat Pancakes', '49', 'Oats, banana, date syrup'),
                   ('Fish Of The Morning', '71', 'Cured trout, potato cake, a poached egg'),
                   ('Garden Plate', '55', 'Vegan: beans, mushrooms, avocado')],
        'notes': ['Children up to ten eat at half the price.', 'Please tell us about allergies before you order. Our '
                  'kitchen works with nuts, milk, eggs and wheat, and small traces of them can be in every dish.',
                  'Prices are for one guest and include service.'],
        'foot': [('Address', ['12 Sample Street', 'Exampletown']), ('Hours', ['Sunday to Friday 08:00 - 23:00', 'Saturday closed']),
                 ('Contact', ['000-000-0000', 'hello@lantern.example'])],
        'dialog': 'Before you go on',
        'cookies': 'This site keeps small files on your device so that it can remember your table, your language and what you looked at.',
        'yes': 'Fine'},
    'he': {
        'dir': 'rtl', 'locale': 'he-IL', 'title': 'תפריט בוקר - פנס הנייר',
        'nav': ['תפריט בוקר', 'עלינו', 'איך מגיעים', 'שולחנות גדולים ואירועים', 'שובר מתנה'],
        'head': 'תפריט בוקר', 'lead': 'צלחות קטנות למרכז השולחן ומנה חמה אחת לכל אורח',
        'hours': 'בכל יום, 08:00 - 11:30',
        'intro': ['השולחן ערוך עוד לפני שהתיישבתם:', 'לחם מהתנור שלנו, חמאה, שתי ריבות וקערית זיתים.',
                  'ארבעה סלטים קטנים שמתחלפים מדי שבוע, גבינה לבנה עם עשבי תיבול, חציל מעושן וגזר כבוש.',
                  'מיץ תפוזים או גזר סחוט, וקפה או תה כמה שתרצו.', 'ואז בוחרים מנה חמה אחת:'],
        'dishes': [('ביצים במחבת נחושת', '64', 'שתי ביצים ברוטב עגבניות ופלפלים עם כף יוגורט סמיך'),
                   ('חביתה ירוקה', '58', 'שלוש ביצים, תרד, כרישה וגבינה צעירה'),
                   ('טוסט הפנס', '52', 'לחם מחמצת, גבינה רכה, אגסים צלויים'),
                   ('פנקייק שיבולת שועל', '49', 'שיבולת שועל, בננה, סילאן'),
                   ('דג של בוקר', '71', 'פורל כבוש, לביבת תפוחי אדמה, ביצה עלומה'),
                   ('צלחת גינה', '55', 'טבעוני: שעועית, פטריות, אבוקדו')],
        'notes': ['ילדים עד גיל עשר בחצי מחיר.', 'ספרו לנו על אלרגיות לפני ההזמנה. במטבח יש אגוזים, חלב, ביצים וחיטה.',
                  'המחירים לאורח אחד וכוללים שירות.'],
        'foot': [('כתובת', ['רחוב הדוגמה 12', 'עיר הדוגמה']), ('שעות', ['ראשון עד שישי 08:00 - 23:00', 'שבת סגור']),
                 ('קשר', ['000-000-0000', 'hello@lantern.example'])],
        'dialog': 'רגע לפני שממשיכים',
        'cookies': 'האתר שומר קבצים קטנים במכשיר כדי לזכור את השולחן, את השפה ואת מה שראיתם.', 'yes': 'בסדר'},
}


def boxes(inner: str, depth: int = 4, name: str = 'box') -> str:
    """The nested boxes a page builder puts around every piece."""
    for n in range(depth):
        inner = f'\n<div class="pb-{name} pb-{name}-{n}" data-pb="{{&quot;n&quot;:{n}}}">\n{inner}\n</div>'
    return inner


def section(*pieces: str) -> str:
    return '<section class="pb-section">' + boxes('<section class="pb-inner">' + ''.join(pieces) + '</section>', 3, 'column') + '</section>'


def head(p: dict) -> str:
    style = lambda n: '<style id="pb-style-%d">\n%s</style>\n' % (n, ''.join(     # noqa: E731
        f'.pb-{n}-{k} > .pb-box {{ margin: {k % 9}px 0 {k % 5}px; color: #{k * 7919 % 0xffffff:06x}; }}\r\n' for k in range(56)))
    links = ''.join(f'<link rel="stylesheet" id="part-{n}-css" href="https://lantern.example/parts/{n}.css?ver=1.{n}" media="all" />\n'
                    for n in range(40))
    small = ''.join(f'<script src="https://lantern.example/parts/{n}.js?ver=1.{n}" id="part-{n}-js"></script>\n' for n in range(10))
    return (f'<head>\n\t<meta charset="UTF-8">\n\t<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'\t<!-- Site tags -->\r\n\t<meta name="site-check" content="0000" />\n\t<!-- / Site tags -->\r\n'
            f'\t<title>{p["title"]}</title>\n\t<meta property="og:locale" content="{p["locale"].replace("-", "_")}" />\n'
            + ''.join(style(n) for n in range(7)) + links + small
            + '<!-- Pixel -->\r\n<script>\r\n!function(a,b){a.px=b}(window,[]);\r\npx.push(["init","0000"]);\r\n</script>\r\n'
              '<noscript><img height="1" width="1" style="display:none"\r\nsrc=https://pixel.example/tr?id=0000&ev=View\r\n/></noscript>\r\n'
              '<!-- End Pixel -->\r\n\r\n' + BOM + BOM
            + '<!-- Tag Manager -->\r\n' + TAG_MANAGER + '<!-- End Tag Manager -->\r\n\r\n'
            + '<!-- Site measure --><script async src="https://tags.example/m.js"></script>\r\n<script>\r\nfunction gtag(){dataLayer.push('
              'arguments);}\r\ngtag("js", new Date());\r\n</script>\r\n'
            # the mistake: this comment is not closed here, so it swallows the end of the head and the body tag
            + '<!-- Tag Manager -->\r\n' + TAG_MANAGER + f'<!-- End Tag Manager {DASH}>\r\n'
            + '<link rel="icon" href="https://lantern.example/icon.png" />\n' + style(7) + '</head>\n')


def menu(lang: str) -> bytes:
    p = PAGES[lang]
    nav = lambda: ''.join(boxes(f'<h2 class="pb-title"><a href="https://lantern.example/{n}/">{t}</a></h2>')      # noqa: E731
                          for n, t in enumerate(p['nav']))
    icons = ''.join(boxes('<span class="pb-icon"></span>', 3) for _ in range(3))
    logo = boxes('<a href="https://lantern.example/"><img src="https://lantern.example/logo.png" alt=""></a>')
    dish = lambda d: (f'<li class="pb-dish"><div class="pb-dish-text"><div class="pb-dish-head"><span class="pb-dish-name">{d[0]}</span>'     # noqa: E731
                      f'<span class="pb-dots"></span></div><p class="pb-dish-about">{d[2]}<br>{d[1]}</p></div></li>')
    column = lambda dishes: boxes('<span class="pb-line"></span>', 3) + boxes('<ul class="pb-list">' + '\n'.join(map(dish, dishes)) + '</ul>', 2)      # noqa: E731
    foot = ''.join(boxes(f'<h6><span>{t}</span></h6><p>' + '<br>\n'.join(rows) + '</p><p></p>') for t, rows in p['foot'])
    small_nav = '<nav><ul>' + ''.join(f'<li><a href="https://lantern.example/{n}/">{t}</a></li>' for n, t in enumerate(p['nav'])) + '</ul></nav>'
    late = ''.join(f'<script id="late-{n}-js">\nvar late_{n} = {{"on":true,"list":[' + ','.join(str(n * k) for k in range(420)) + ']};\n</script>\n'
                   for n in range(24))
    body = (f'<body class="pb-page {p["dir"]}">\n' + NO_SCRIPT + f'\n<a class="skip" href="#content">{p["head"]}</a>\n<header>'
            + section(nav()) + section(icons, logo) + section(nav()) + '</header>\n<div id="content">'
            + section(boxes(f'<h2>{p["head"]}</h2>'))
            + section(boxes(f'<h2>{p["lead"]}</h2>'), boxes(f'<h2>{p["hours"]}</h2>'),
                      boxes(''.join(f'<p>{line}</p>\n' for line in p['intro'])))
            + section(column(p['dishes'][:3]), column(p['dishes'][3:]))
            + section(boxes('<p>' + p['notes'][0] + '<br>\n' + p['notes'][1] + f'</p>\n<p>{p["notes"][2]}</p>'))
            + '</div>\n<footer>' + section(foot, logo) + '</footer>\n<script type="speculationrules">\n{"prefetch":[]}\n</script>\n'
            + NO_SCRIPT + NO_SCRIPT + '<script>var ready = "<p>not text</p>";</script>\n'
            + section(boxes('<a href="https://lantern.example/"><svg viewBox="0 0 8 8"><path d="M0 0h8v8H0z"></path></svg></a>'), small_nav, small_nav)
            + section(boxes('<iframe src="https://map.example/" loading="lazy"></iframe>'))
            + section(boxes(f'<h2>{p["dialog"]}</h2>'), boxes(f'<p>{p["cookies"]}</p>'), boxes(f'<a role="button"><span><span>{p["yes"]}</span></span></a>'))
            + '\n' + late + '<!-- Dialog -->\r\n<div class="dialog" hidden><style>.dialog { display: none }</style><div class="dialog-in"></div></div>\r\n'
            '<!-- Start of chat widget -->\r\n<script>\r\nwindow.chat = {id: "0000"};\r\n</script>\r\n<!-- End of chat widget -->\r\n</body>\n</html>\n')
    return (f'<!doctype html>\n<html lang="{p["locale"]}" dir="{p["dir"]}">\n' + head(p) + body).encode('utf-8')

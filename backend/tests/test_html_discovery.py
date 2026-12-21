from app.crawlers.html_parser import discover_page_links, parse_page
from app.services.platform_detection import detect_platform


def test_parser_extracts_visible_text_and_discovers_official_links():
    page = parse_page(
        """
        <html><head><title>Example Journal</title><style>hidden style</style></head>
        <body><h1>Example Journal</h1><script>hidden script</script>
        <a href="/authors/guide">Guide for Authors</a>
        <a href="https://submit.example.com/login">Submit Your Manuscript</a>
        <a href="/news">Latest news</a></body></html>
        """,
        "https://journal.example/home",
    )
    assert page.title == "Example Journal"
    assert "hidden script" not in page.text
    assert "hidden style" not in page.text
    links = discover_page_links(page)
    assert links.guideline_urls == ("https://journal.example/authors/guide",)
    assert links.submission_urls == ("https://submit.example.com/login",)


def test_parser_discovers_submit_an_article_link():
    page = parse_page(
        """
        <html><head><title>Journal</title></head><body>
        <a href="https://www.editorialmanager.com/jmmb/login.asp">Submit an article</a>
        <a href="/page/jmmb/submission-guidelines">Submission Guidelines</a>
        </body></html>
        """,
        "https://www.worldscientific.com/toc/jmmb/0/0",
    )

    links = discover_page_links(page)
    assert links.submission_urls == (
        "https://www.editorialmanager.com/jmmb/login.asp",
    )


def test_parser_discovers_known_submission_platform_link_by_host():
    page = parse_page(
        """
        <html><head><title>Submission Guidelines</title></head><body>
        <a href="https://www.editorialmanager.com/jmmb/login.asp">online</a>
        <a href="https://www.editorialmanager.com/jmmb/preRegistration.asp">register</a>
        <a href="https://mc.manuscriptcentral.com/societyimages/journal/form.pdf">Copyright</a>
        <a href="/page/authors/author-rights">Author Rights</a>
        </body></html>
        """,
        "https://www.worldscientific.com/page/jmmb/submission-guidelines",
    )

    links = discover_page_links(page)
    assert links.submission_urls == (
        "https://www.editorialmanager.com/jmmb/login.asp",
        "https://www.editorialmanager.com/jmmb/preRegistration.asp",
    )


def test_parser_skips_pdf_guidelines_and_uses_html_author_resources():
    page = parse_page(
        """
        <html><head><title>Journal</title></head><body>
        <a href="https://journal.example/fileasset/instructions.pdf">Instructions for Authors</a>
        <a href="https://journal.example/page/author/authors">author resource center</a>
        </body></html>
        """,
        "https://journal.example/home",
    )

    links = discover_page_links(page)
    assert links.guideline_urls == ("https://journal.example/page/author/authors",)


def test_parser_detects_login_and_captcha_without_bypassing():
    login = parse_page(
        '<form><input type="password"><button>Sign in</button></form>',
        "https://submit.example.com",
    )
    captcha = parse_page("<div>Verify you are human with CAPTCHA</div>", "https://x.example")
    robot_challenge = parse_page("<div>Are you a robot?</div>", "https://x.example")
    assert login.requires_login is True
    assert captcha.has_captcha is True
    assert robot_challenge.has_captcha is True
    assert captcha.cloudflare_challenge is False
    assert robot_challenge.cloudflare_challenge is False


def test_parser_detects_science_direct_cloudflare_challenge():
    page = parse_page(
        """<title>ScienceDirect</title><body>There was a problem providing the content
        you requested ::CLOUDFLARE_ERROR_1000S_BOX::</body>""",
        "https://www.sciencedirect.com/journal/example/publish/guide-for-authors",
    )

    assert page.has_captcha is True


def test_parser_detects_cloudflare_just_a_moment_challenge():
    page = parse_page(
        "<html><head><title>Just a moment...</title></head>"
        "<body><div class='main-content'>Just a moment...</div></body></html>",
        "https://www.worldscientific.com/toc/jmmb/0/0?__cf_chl_rt_tk=token",
    )

    assert page.has_captcha is True
    assert page.cloudflare_challenge is True


def test_parser_detects_localized_cloudflare_challenge():
    page = parse_page(
        "<html><head><title>请稍候…</title></head><body>"
        "<div>www.worldscientific.com 正在进行安全验证</div>"
        "<div>本网站使用安全服务防护恶意自动程序。</div>"
        "</body></html>",
        "https://www.worldscientific.com/toc/jmmb/0/0?__cf_chl_rt_tk=token",
    )

    assert page.has_captcha is True
    assert page.cloudflare_challenge is True


def test_parser_detects_cloudflare_challenge_from_platform_markup():
    page = parse_page(
        "<html><head><title>Wait</title></head><body>"
        "<script src='https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1'></script>"
        "</body></html>",
        "https://www.worldscientific.com/toc/jmmb/0/0",
    )

    assert page.has_captcha is True
    assert page.cloudflare_challenge is True


def test_platform_detection_uses_url_and_page_evidence():
    editorial = detect_platform(
        "https://www.editorialmanager.com/example/default.aspx",
        "Editorial Manager",
        "Login",
    )
    scholarone = detect_platform(
        "https://mc.manuscriptcentral.com/example",
        "Manuscript Central",
        "Sign in",
    )
    ojs = detect_platform(
        "https://journal.example/index.php/example/about/submissions",
        "Submissions",
        "Open Journal Systems",
    )
    unknown = detect_platform("https://example.com", "Example", "No platform evidence")
    assert editorial.code == "EDITORIAL_MANAGER"
    assert editorial.confidence >= 0.95
    assert scholarone.code == "SCHOLARONE"
    assert ojs.code == "OJS"
    assert unknown.code == "UNKNOWN"
    assert unknown.confidence == 0

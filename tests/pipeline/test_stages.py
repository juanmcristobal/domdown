from __future__ import annotations

from bs4 import BeautifulSoup
import pytest

from domdown._core import DomdownOptions, HtmlMetadata, PipelineContext
from domdown.stages import (
    CleanStage,
    FrontmatterStage,
    MarkdownStage,
    MetadataStage,
    ParseStage,
    PipelineStage,
    PostProcessStage,
    PreserveStage,
)
from domdown.stages.clean import _fallback_root


def test_parse_stage_builds_the_document_tree() -> None:
    """The parse stage should attach a BeautifulSoup tree to the context."""

    context = ParseStage().run(PipelineContext(html="<html><body><p>x</p></body></html>", options=DomdownOptions()))

    assert context.document is not None
    assert context.document.body is not None


def test_metadata_stage_extracts_metadata() -> None:
    """The metadata stage should populate the metadata slot."""

    soup = BeautifulSoup(
        "<html><head><meta property='og:title' content='Title' /></head><body><div class='p-tags'>alpha/beta</div></body></html>",
        "lxml",
    )
    context = PipelineContext(html="", options=DomdownOptions(), document=soup)

    context = MetadataStage().run(context)

    assert context.metadata is not None
    assert context.metadata.title == "Title"


def test_metadata_stage_leaves_context_unchanged_without_document() -> None:
    """The metadata stage should no-op when no document was selected."""

    context = PipelineContext(html="", options=DomdownOptions())

    result = MetadataStage().run(context)

    assert result is context
    assert result.metadata is None


def test_preserve_stage_resolves_relative_links_and_images() -> None:
    """The preserve stage should resolve URLs against the configured base."""

    soup = BeautifulSoup(
        "<div><a href='/story'>Story</a><img srcset='/img-1x.png 1x, /img-2x.png 2x' data-src='/img.png' src='data:image/gif;base64,x' /></div>",
        "lxml",
    )
    context = PipelineContext(
        html="",
        options=DomdownOptions(base_url="https://example.com"),
        document=soup.div,
    )

    context = PreserveStage().run(context)

    assert context.document.a["href"] == "https://example.com/story"
    assert context.document.img["src"] == "https://example.com/img.png"
    assert context.document.img["srcset"] == "https://example.com/img-1x.png 1x, https://example.com/img-2x.png 2x"


def test_preserve_stage_can_derive_a_base_url_from_metadata_when_options_do_not_provide_one() -> None:
    """Document metadata should provide a fallback base for relative links and images."""

    soup = BeautifulSoup(
        "<div><a href='/story'>Story</a><img srcset='/img-1x.png 1x, /img-2x.png 2x' data-src='/img.png' src='data:image/gif;base64,x' /></div>",
        "lxml",
    )
    context = PipelineContext(
        html="",
        options=DomdownOptions(),
        document=soup.div,
        metadata=HtmlMetadata(source="https://example.com/articles/feature/"),
    )

    context = PreserveStage().run(context)

    assert context.document.a["href"] == "https://example.com/story"
    assert context.document.img["src"] == "https://example.com/img.png"
    assert context.document.img["srcset"] == "https://example.com/img-1x.png 1x, https://example.com/img-2x.png 2x"


def test_preserve_stage_keeps_absolute_links_when_base_url_is_inferred() -> None:
    """Inferred bases should not rewrite already absolute links."""

    soup = BeautifulSoup("<div><a href='https://example.com/story'>Story</a></div>", "lxml")
    context = PipelineContext(
        html="",
        options=DomdownOptions(),
        document=soup.div,
        metadata=HtmlMetadata(source="https://example.com/articles/feature/"),
    )

    context = PreserveStage().run(context)

    assert context.document.a["href"] == "https://example.com/story"


def test_preserve_stage_handles_missing_document_and_lazy_image_sources() -> None:
    """The preserve stage should no-op without a document and resolve lazy image sources."""

    empty_context = PipelineContext(html="", options=DomdownOptions())
    assert PreserveStage().run(empty_context) is empty_context

    soup = BeautifulSoup(
        "<div><img data-lazy-src='/lazy.png' /></div>",
        "lxml",
    )
    context = PipelineContext(html="", options=DomdownOptions(base_url="https://example.com"), document=soup.div)

    context = PreserveStage().run(context)

    assert context.document.img["src"] == "https://example.com/lazy.png"


def test_markdown_stage_renders_markdown_text() -> None:
    """The markdown stage should render the document subtree."""

    soup = BeautifulSoup("<div><p>Hello</p><ul><li>One</li></ul></div>", "lxml")
    context = PipelineContext(html="", options=DomdownOptions(), document=soup.div)

    context = MarkdownStage().run(context)

    assert context.markdown == "Hello\n\n- One"


def test_postprocess_stage_normalizes_markdown() -> None:
    """The postprocess stage should sanitize the final markdown string."""

    context = PipelineContext(html="", options=DomdownOptions(), markdown="A\r\n\r\n\r\nB  \n")

    context = PostProcessStage().run(context)

    assert context.markdown == "A\n\nB"


def test_pipeline_stage_protocol_raises_not_implemented_error() -> None:
    """The abstract pipeline stage contract should remain explicit."""

    class DummyStage(PipelineStage):
        name = "dummy"

    with pytest.raises(NotImplementedError):
        DummyStage().run(PipelineContext(html="", options=DomdownOptions()))


def test_frontmatter_stage_combines_metadata_and_body() -> None:
    """The frontmatter stage should prepend rendered metadata when enabled."""

    context = PipelineContext(
        html="",
        options=DomdownOptions(),
        metadata=HtmlMetadata(title="Title"),
        markdown="Body",
    )

    context = FrontmatterStage().run(context)

    assert context.frontmatter == "---\ntitle: Title\ndomdown_version: 0.4.0\n---"
    assert context.rendered_document == "---\ntitle: Title\ndomdown_version: 0.4.0\n---\nBody"


def test_clean_stage_keeps_full_page_when_the_selected_root_is_only_a_javascript_shell() -> None:
    """Portal pages with placeholder main shells should fall back to the full body."""

    soup = BeautifulSoup(
        """
        <html>
          <body>
            <header class="masthead">
              <nav>Skip to navigation Main content</nav>
            </header>
            <main id="cp-main" class="portal-content-area">
              <div id="cp-content">
                <div id="searchbrowseapp">
                  <div data-ui-view="">
                    This app needs JavaScript to run. Please enable JavaScript in your browser and try again.
                  </div>
                </div>
              </div>
            </main>
            <nav class="pfe-navigation">Utilities Subscriptions Downloads</nav>
            <section class="advisory-list">
              <h1>Security Advisories</h1>
              <p>Advisory one</p>
            </section>
          </body>
        </html>
        """,
        "lxml",
    )

    context = PipelineContext(html="", options=DomdownOptions(), document=soup)

    context = CleanStage().run(context)

    assert context.cleaned_html is not None
    assert "This app needs JavaScript to run" not in context.cleaned_html
    assert "Utilities Subscriptions Downloads" in context.cleaned_html
    assert "Security Advisories" in context.cleaned_html


def test_clean_stage_restores_article_when_cleanup_removes_all_selected_text(monkeypatch) -> None:
    html = """
    <html><body><main>
      <img class="search-mobile" src="/search.png">
      <div class="container-divider"></div>
      <div class="container"><div class="article-container">
        <article class="article">
          <section class="article-info">
            <div class="article-content"><div class="article-body">
              <h2>What happened?</h2>
              <p>A limited number of users were impacted by this incident. The affected
              downloads were removed, and the company released a security update. Users
              should install the update and run a full security scan.</p>
            </div></div>
          </section>
        </article>
      </div></div>
    </main></body></html>
    """

    soup = BeautifulSoup(html, "lxml")
    context = PipelineContext(html=html, options=DomdownOptions(emit_frontmatter=False), document=soup)
    context.node_ids = {id(node): index for index, node in enumerate(soup.find_all(True), start=1)}
    monkeypatch.setattr("domdown.stages.clean.choose_root", lambda document, _prefer: document.main)

    result = CleanStage().run(context)

    assert result.document is not None
    assert "A limited number of users were impacted by this incident." in result.document.get_text(" ", strip=True)
    assert "security scan" in result.document.get_text(" ", strip=True)
    assert result.selected_strategy == "cleanup-content-loss-fallback"
    assert result.selected_root_id is not None
    assert any("returned the original article content" in warning for warning in result.warnings)


def test_clean_stage_does_not_restore_short_content_removed_by_cleanup(monkeypatch) -> None:
    html = "<html><body><main><section class='article-info'>One short label</section></main></body></html>"
    soup = BeautifulSoup(html, "lxml")
    context = PipelineContext(html=html, options=DomdownOptions(emit_frontmatter=False), document=soup)
    context.node_ids = {id(node): index for index, node in enumerate(soup.find_all(True), start=1)}
    monkeypatch.setattr("domdown.stages.clean.choose_root", lambda document, _prefer: document.main)

    result = CleanStage().run(context)

    assert result.document is not None
    assert result.document.get_text(" ", strip=True) == ""
    assert result.selected_strategy == "choose_root"
    assert not any("returned the original article content" in warning for warning in result.warnings)


def test_clean_stage_falls_back_to_body_when_the_selected_root_is_empty() -> None:
    """Pages with an empty matched shell should still render body content."""

    soup = BeautifulSoup(
        """
        <html>
          <body>
            <main class="empty-shell"></main>
            <header>Site navigation</header>
            <h1>Security bulletin</h1>
            <p>Improper privilege management in the desktop application.</p>
          </body>
        </html>
        """,
        "lxml",
    )

    context = CleanStage().run(PipelineContext(html="", options=DomdownOptions(), document=soup))

    assert context.cleaned_html is not None
    assert "Security bulletin" in context.cleaned_html
    assert "Improper privilege management" in context.cleaned_html


def test_fallback_root_tries_main_then_html() -> None:
    """Document fallbacks should continue when body is unavailable or empty."""

    soup = BeautifulSoup("<html><head></head><body></body></html>", "lxml")
    main = soup.new_tag("main")
    main.string = "Main content"
    soup.html.append(main)
    current = soup.new_tag("div")

    assert _fallback_root(soup, current) is main

    main.decompose()
    soup.head.string = "HTML fallback content"

    assert _fallback_root(soup, current) is soup.html

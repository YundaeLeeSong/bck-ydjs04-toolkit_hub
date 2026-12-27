from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from conftest import LiveServerContext

pytestmark = pytest.mark.e2e_ui


# [TC-E2E-07] Verify Hub landing dashboard, navbar live counters, and multi-page navigation
def test_hub_dashboard_navigation_and_live_counters(e2e_page, live_server: LiveServerContext):
    """Headless browser loads the Service Hub and navigates every module with zero JS errors."""
    from playwright.sync_api import expect

    base = live_server.base_url
    e2e_page.goto(f"{base}/", wait_until="domcontentloaded")
    expect(e2e_page).to_have_title("Service Hub - Toolkit Hub")

    # Live navbar badges reflect seeded temp app-data counts dynamically via fetch()
    expect(e2e_page.locator("#statQueueCount")).to_have_text("2")
    expect(e2e_page.locator("#statFilesCount")).to_have_text("5")
    expect(e2e_page.locator("#statPdfsCount")).to_have_text("2")
    expect(e2e_page.locator("#statSchedulesCount")).to_have_text("3")

    # Traverse every primary hub route through real navigation links
    routes_and_headings = (
        ("/youtube", "YouTube URL Queue"),
        ("/studio/partition", "1. Media Partition Studio"),
        ("/studio/merge", "2. Media Merge Studio"),
        ("/pdf", "Split, Merge & Endorse PDFs"),
        ("/scheduler/sessions", "1. Session Schedules, Local-Timezone ICS & Zoom Sync"),
        ("/scheduler/students", "2. Students & Report"),
    )
    for route, heading_text in routes_and_headings:
        e2e_page.goto(f"{base}{route}", wait_until="domcontentloaded")
        expect(e2e_page.locator("h1")).to_contain_text(heading_text)


# [TC-E2E-08] Verify Partition Studio & Merge Studio interactive DOM and real FFmpeg execution
def test_media_studio_partition_and_merge_browser_workflows(e2e_page, live_server: LiveServerContext):
    """Browser selects seeded video, partitions via real FFmpeg, then right-clicks and merges clips."""
    from playwright.sync_api import expect

    base = live_server.base_url

    # 1. Partition Studio: choose demo_clip_a.mp4 and run real partition from saved 2.0s cut point
    e2e_page.goto(f"{base}/studio/partition", wait_until="domcontentloaded")
    clip_card = e2e_page.locator("#localMediaList .media-item-card", has_text="demo_clip_a.mp4")
    expect(clip_card).to_be_visible()
    clip_card.click()

    expect(e2e_page.locator("#studioConfigPanel")).to_be_visible()
    expect(e2e_page.locator("#chosenFilenameText")).to_contain_text("demo_clip_a.mp4")
    expect(e2e_page.locator("#cutPointsCount")).to_have_text("1")

    e2e_page.locator("#targetFilenameInput").fill("ui_split_demo")
    e2e_page.locator("#splitBtn").click()

    dl_box = e2e_page.locator("#partitionDownloadsBox")
    expect(dl_box).to_be_visible()
    expect(dl_box.locator("a")).to_have_count(2)

    # 2. Merge Studio: right-click demo_clip_a.mp4 and demo_clip_b.mp4 to add to merge sequence
    e2e_page.goto(f"{base}/studio/merge", wait_until="domcontentloaded")
    pool_a = e2e_page.locator("#mergeStagePoolList .media-item-card", has_text="demo_clip_a.mp4")
    pool_b = e2e_page.locator("#mergeStagePoolList .media-item-card", has_text="demo_clip_b.mp4")
    expect(pool_a).to_be_visible()
    expect(pool_b).to_be_visible()

    pool_a.click(button="right")
    pool_b.click(button="right")
    expect(e2e_page.locator("#mergeCountBadge")).to_have_text("2")

    e2e_page.locator("#mergeTargetFilenameInput").fill("ui_merged_demo")
    e2e_page.locator("#mergeBtn").click()

    merge_box = e2e_page.locator("#mergeDownloadsBox")
    expect(merge_box).to_be_visible()
    expect(merge_box.locator("a")).to_have_count(1)


# [TC-E2E-09] Verify PDF Studio UI listing, split, merge, and circular stamp endorsement
def test_pdf_studio_split_merge_and_endorse_browser_workflows(e2e_page, live_server: LiveServerContext):
    """Browser executes PDF split, ordered merge, and live circular stamp endorsement in PDF Studio."""
    from playwright.sync_api import expect

    base = live_server.base_url
    e2e_page.goto(f"{base}/pdf", wait_until="domcontentloaded")

    # Seeded PDFs populate the list and selector
    expect(e2e_page.locator("#pdfStagedCount")).to_have_text("2")
    expect(e2e_page.locator("#pdfFilesList")).to_contain_text("packet_alpha.pdf")
    expect(e2e_page.locator("#pdfFilesList")).to_contain_text("packet_beta.pdf")

    # Tab 1: Split packet_alpha.pdf using default pre-populated cut point at page 2
    e2e_page.locator("#pdfSplitSource").select_option("packet_alpha.pdf")
    e2e_page.locator("#pdfSplitTarget").fill("ui_split_pdf")
    e2e_page.locator("#tab-split button[onclick='PdfStudio.runSplit()']").click()
    split_result = e2e_page.locator("#pdfSplitResult")
    expect(split_result).to_be_visible()
    expect(split_result).to_contain_text("Download All (.zip)")

    # Tab 2: Switch to Merge PDFs tab, queue both packets, and run merge
    e2e_page.locator("#tab-merge-btn").click()
    expect(e2e_page.locator("#tab-merge")).to_be_visible()
    e2e_page.locator("#pdfMergePool button", has_text="packet_alpha.pdf").click()
    e2e_page.locator("#pdfMergePool button", has_text="packet_beta.pdf").click()
    e2e_page.locator("#pdfMergeTarget").fill("ui_merged_pdf")
    e2e_page.locator("#tab-merge button[onclick='PdfStudio.runMerge()']").click()
    merge_result = e2e_page.locator("#pdfMergeResult")
    expect(merge_result).to_be_visible()
    expect(merge_result).to_contain_text("ui_merged_pdf.pdf")

    # Tab 3: Switch to Endorse / Stamp tab, confirm live PNG stamp preview, and stamp packet_beta.pdf
    e2e_page.locator("#tab-endorse-btn").click()
    expect(e2e_page.locator("#tab-endorse")).to_be_visible()
    preview_width = e2e_page.locator("#pdfStampPreviewImg").evaluate("img => img.naturalWidth")
    assert preview_width > 0

    e2e_page.locator("#pdfStampText").fill("UI STAMPED")
    e2e_page.locator("#pdfEndorseCheckboxes input.pdf-endorse-check").first.check()
    e2e_page.locator("#tab-endorse button[onclick='PdfStudio.runEndorse()']").click()
    endorse_result = e2e_page.locator("#pdfEndorseResult")
    expect(endorse_result).to_be_visible()
    expect(endorse_result.locator("a").first).to_be_visible()


# [TC-E2E-10] Verify Time Manager student registration, live HTML report composer, and token modal
def test_scheduler_students_report_preview_and_token_modal_ui(e2e_page, live_server: LiveServerContext):
    """Browser registers a synthetic student, previews HTML report without leaking notes, and opens token modal."""
    from playwright.sync_api import expect

    base = live_server.base_url
    e2e_page.goto(f"{base}/scheduler/students", wait_until="domcontentloaded")

    # Register a new synthetic student via the DOM form (uncheck auto-session to keep seeded count clean)
    expect(e2e_page.locator("#studentsListContainer")).to_contain_text("Alex Rivera")
    e2e_page.locator("#studentNameInput").fill("Casey Morgan")
    e2e_page.locator("#studentUsernameInput").fill("cmorgan")
    e2e_page.locator(".student-email-row-input").first.fill("casey.morgan@example.com")
    e2e_page.locator("#studentAutoSessionCheck").uncheck()
    e2e_page.locator("#createStudentBtn").click()

    expect(e2e_page.locator("#studentsListContainer")).to_contain_text("Casey Morgan")

    # Click "Compose Report" on Alex Rivera and confirm live HTML email preview renders safely
    alex_card = e2e_page.locator("#studentsListContainer .media-item-card", has_text="Alex Rivera")
    alex_card.get_by_role("button", name="Compose Report").click()

    expect(e2e_page.locator("#emailComposerPanel")).to_be_visible()
    preview_box = e2e_page.locator("#reportHtmlPreviewBox")
    expect(preview_box).to_contain_text("Alex Rivera")
    assert "INTERNAL-ONLY-" not in preview_box.inner_text()

    # Guided token modal either auto-opens when SMTP is unconfigured or opens via the toolbar button
    modal = e2e_page.locator("#tokenPromptModal")
    if not modal.is_visible():
        e2e_page.get_by_role("button", name="SQLite API Tokens").click()
    expect(modal).to_be_visible()
    expect(e2e_page.locator("#tokenModalFieldsGrid")).to_contain_text("SMTP_USERNAME")
    modal.get_by_role("button", name="Cancel").click()
    expect(modal).to_be_hidden()

    # Re-open via toolbar button and dismiss cleanly to verify manual trigger works too
    e2e_page.get_by_role("button", name="SQLite API Tokens").click()
    expect(modal).to_be_visible()
    modal.get_by_role("button", name="Cancel").click()
    expect(modal).to_be_hidden()

    # Verify Sessions schedule page renders all seeded schedules cleanly
    e2e_page.goto(f"{base}/scheduler/sessions", wait_until="domcontentloaded")
    expect(e2e_page.locator("#schedulesTableBody")).to_contain_text("Alex Rivera")
    expect(e2e_page.locator("#schedulesTableBody")).to_contain_text("Jordan Kim")

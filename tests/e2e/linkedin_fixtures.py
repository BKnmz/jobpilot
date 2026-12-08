"""Hand-made minimal LinkedIn-like pages for the offline browser tests. All data is invented.

They copy only the structure the readers rely on: componentkey on cards, the <p> order inside a
card, data-sdui-screen on the detail pane, the expandable text box for the description.
"""
import html
import json


def card(job_id, title, company, location, *tail, verified=False):
    """A result card the way the new layout builds it: title <p> (hidden span + aria-hidden span),
    company <p>, location <p>, then optional social/salary <p>, the age <p> and flag <p>s."""
    hidden = f"{title} (Verified job)" if verified else ""
    key = f"job-card-component-ref-{job_id}"
    return (f'<div><div role="button" tabindex="0" componentkey="{key}"><div componentkey="{key}">'
            f'<figure aria-hidden="true"><svg id="company-accent-4"></svg></figure>'
            f'<p><span class="vh">{hidden}</span><span aria-hidden="true">{title}</span></p>'
            f'<div><p>{company}</p></div><p>{location}</p>{"".join(tail)}</div></div></div>')


def age(long, short):
    return f'<p><span>{long}</span><span aria-hidden="true">{short}</span></p>'


SEP = "<p> · </p>"

CARDS_PAGE = "<html><body><div data-testid='lazy-column' componentkey='SearchResultsMainContent'>" + "".join([
    card("2000000001", "Test Analyst (m/w/d)", "Example GmbH", "Berlin (Hybrid)",
         "<p><span>1 connection works here</span></p>", age("Posted 5 days ago", "5 days ago"), SEP,
         "<p>Promoted</p>", verified=True),
    card("2000000002", "Sample Engineer", "Demo AG", "Hamburg",
         "<p><span>48K EUR/yr - 60K EUR/yr</span></p>", age("Posted 1 week ago", "1 week ago"), SEP,
         "<p>Be an early applicant</p>", SEP, "<p>Easy Apply</p>"),
    card("2000000003", "Viewed Role", "Seen GmbH", "Bremen", "<p>Viewed</p>", SEP, "<p>Promoted</p>"),
    card("2000000004", "Deutsche Stelle (m/w/d)", "Beispiel AG", "München",
         age("Vor 2 Tagen veröffentlicht", "vor 2 Tagen"), SEP, "<p>Gesponsert</p>"),
    card("2000000005", "Saved Role", "Kept GmbH", "Köln", "<p>Saved</p>"),
    card("2000000006", "Plain Role", "Bare GmbH", "Ulm"),
]) + "</div></body></html>"


def result_page(jobs, details) -> str:
    """A result page whose cards can be clicked: a click fills the detail pane from `details`
    (job id -> {title, company, meta, description}) like LinkedIn's right-hand pane does.

    jobs: list of dicts with id, title, company, location, tail (list of HTML strings)."""
    cards = "".join(card(j["id"], j["title"], j["company"], j["location"], *j.get("tail", [])) for j in jobs)
    data = json.dumps(details)
    return f"""<html><head><title>Jobs | LinkedIn</title>
<style>div[role=button] {{ display:block; height:40px; border:1px solid #ccc }}</style></head><body>
<div data-testid="lazy-column" componentkey="SearchResultsMainContent" style="height:300px;overflow:auto">{cards}</div>
<div data-sdui-screen="com.example.flagshipnav.jobs.SemanticJobDetails" id="pane"></div>
<script>
const DATA = {data};
document.querySelectorAll('div[role="button"]').forEach(c => c.addEventListener('click', () => {{
  const id = c.getAttribute('componentkey').replace('job-card-component-ref-', '');
  const d = DATA[id]; if (!d) return;
  setTimeout(() => {{
    document.getElementById('pane').innerHTML =
      '<a href="https://www.linkedin.com/company/x/" aria-label="Company, ' + d.company + '.">' + d.company + '</a>' +
      '<p><a href="https://www.linkedin.com/jobs/view/' + id + '/">' + d.title + '</a></p>' +
      '<p>' + d.meta + '</p>' +
      '<div><h2>About the job</h2><p><span data-testid="expandable-text-box">' + d.description + '</span></p></div>' +
      '<div id="JobDetails_AboutTheCompany_' + id + '"><span data-testid="expandable-text-box">About the company.</span></div>';
  }}, 80);
}}));
</script></body></html>"""


def view_page(title, company, location, description) -> str:
    """A /jobs/view/<id>/ page (no h1: the title comes from document.title)."""
    return f"""<html><head><title>{html.escape(title)} | {html.escape(company)} | LinkedIn</title></head><body>
<p><a href="https://www.linkedin.com/company/x/" aria-label="Company, {html.escape(company)}.">{html.escape(company)}</a></p>
<p>{html.escape(title)}</p><p>{html.escape(location)} · 3 days ago</p><p>No response insights yet</p>
<h2>About the job</h2><p><span data-testid="expandable-text-box">{html.escape(description)}</span></p>
</body></html>"""

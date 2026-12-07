from magnum import cli, paths, pipeline
from magnum import config as config_module
from magnum.config import Config
from magnum.models import QUALIFIED
from magnum.session import Session
from magnum.sites.hosting import Hosting, HostingError
from magnum.store import Store


def test_demo_runs_end_to_end_with_no_accounts(home, capsys):
    """A fresh clone with nobody at the keyboard still gets from zero leads to built sites."""
    assert cli.main(["demo", "--no-sell", "--limit", "4"]) == 0

    store = Store()
    built = [lead for lead in store.leads("plumber") if lead.slug]
    store.close()
    assert len(built) >= 1
    assert all(lead.status == QUALIFIED for lead in built)
    assert all((paths.SITES / lead.slug / "index.html").exists() for lead in built)
    assert (paths.RESEARCH / "plumber.md").exists()
    assert "Sample mode" in capsys.readouterr().out


def test_menu_status_follows_the_pipeline(home):
    session = Session.open(Config(configured=True))
    try:
        before = pipeline.status(session)
        pipeline.scrape(session, sample=True, limit=5)
        pipeline.qualify(session)
        after = pipeline.status(session)
    finally:
        session.close()

    assert before["scrape"] == "no leads yet"
    assert before["generate"] == "3 designs ready"
    assert after["scrape"] == "5 leads"
    assert "qualified" in after["qualify"]


def test_settings_survive_a_save_and_ignore_unknown_keys(home):
    config_module.save(Config(configured=True, ai="claude-cli", hosting="tunnel"))
    saved = paths.CONFIG_FILE.read_text(encoding="utf-8")
    paths.CONFIG_FILE.write_text(saved.replace("{", '{"from_an_older_version": 1,', 1), encoding="utf-8")

    loaded = config_module.load()

    assert (loaded.ai, loaded.hosting, loaded.configured) == ("claude-cli", "tunnel", True)


def test_parser_knows_every_phase():
    parser = cli.build_parser()
    for phase in pipeline.PHASES:
        assert parser.parse_args([phase.key]).command == phase.key


def test_hosting_failure_is_one_line_and_a_nonzero_exit(home, monkeypatch, capsys):
    def no_port(self):
        raise HostingError("Could not start the local site server: No free port between 8787 and 8836")

    monkeypatch.setattr(Hosting, "start", no_port)

    assert cli.main(["sell"]) == 1
    assert "No free port between 8787 and 8836" in capsys.readouterr().out

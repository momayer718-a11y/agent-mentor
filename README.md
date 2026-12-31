# Agent Mentor

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

A macOS teaching plugin that turns selected Codex and Claude Code work sessions into reviewed, traceable lessons.

Teachers choose what is indexed locally and approve the course material before distribution. In a configured Feishu group, learners can browse the catalog, practice exercises and ask questions; free-form answers may use Codex and approved lesson excerpts.

The offline preview uses bundled simulated material. Real group delivery requires explicit configuration, permissions and teacher approval; private sessions are not automatically published.

## Documentation

This page is a localized project introduction. Follow the links for the detailed technical documentation.

- [Detailed Chinese guide](README.zh-CN.md)

## Offline preview

From a checkout with Python 3.14:

```sh
python3.14 -B plugin/mentor.py preview
python3.14 -B -m unittest discover -s tests
```

The preview reads the bundled demo rather than the teacher archive or Feishu. Real setup requires the documented Codex and Feishu CLI configuration, authorized course sources, and review before sending. The `rehearse` command is not the same as the offline preview: it checks live group membership and can call a real model.

The local teacher index uses plaintext SQLite. Do not commit private logs, tokens, group configuration, or real learner messages. Read the [complete original Chinese guide](README.zh-CN.md) for setup, service modes, approval, revocation and audit details.

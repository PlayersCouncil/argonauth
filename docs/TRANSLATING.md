# Translating The Site

For whoever translates the Player's Council account site into a language, and whoever
looks after the catalogs afterwards.

## The One File You Work On

    app/locale/<language>/LC_MESSAGES/django.po

`<language>` is `fr`, `cs`, `pl`, `pt_BR`, `es`, `de` or `it`. The file is a standard
gettext catalog, and it holds every sentence of the site's own: pages, buttons, error
messages and emails, about 560 of them. Each entry looks like this:

    #: templates/account/login.html
    msgid "Sign In"
    msgstr ""

Write the translation between the quotes of `msgstr`. Leave everything else in the file
exactly as it is: the `msgid` lines, the lines starting `#:` and `#,`, the header at the
top, and the order of the entries. A sentence you leave empty is shown in English.

The line starting `#:` names the files the sentence is used in (under `app/`). When a
sentence could mean two things, open that file and read what is around it.

## Rules

- **Placeholders stay as they are.** `%(name)s`, `%(n)d`, `%s` and `{name}` are filled in by
  the site. Each one in the English must be in the translation, spelled the same, wherever
  your sentence needs it. `%%` is a percent sign and stays `%%`.
- **HTML tags stay; the words inside them are yours.** In
  `<a href="%(url)s">Sign in</a>` translate "Sign in" and keep the tag and its attributes
  untouched. Keep `translate="no"` parts as they are.
- **Line breaks stay.** Where the English starts or ends with `\n`, so must the translation.
  A long `msgstr` may be split over several quoted lines, as the long `msgid`s are.
- **Names are not translated:** Player's Council, PC (as in "PC account": translate
  "account", keep "PC"), GEMP, RedBook, LOTR-TCG Wiki, PC Forum, The Last Homely House,
  CobraCards, Discord, Google, Facebook.
- **One word for one thing.** Decide your words for these first, and use them everywhere:
  Sign In, Sign Out, Register, PC account, Profile, Username, Display Name, Email Address,
  Password, Two-Factor Authentication, Recovery Codes, Sessions, Connected Logins,
  Recognised Browsers. "Two-factor authentication" has that one name in English and should
  have one name in your language.
- **Use the words and the form of address of the reference catalog** (below). Its sentences
  appear on the same pages as yours, so "you" must be the same "you", and "sign in" the
  same verb.
- **Capitals follow your language.** English labels are in Title Case ("Change Password").
  Write labels the way your language writes them, which is sentence case in most.
- **Plain words.** The English is deliberately plain and direct, with no jargon. Keep it
  so. Buttons and labels should stay short: they must fit a phone.
- **Plurals.** An entry with `msgid_plural` has one `msgstr[n]` line for each plural form
  of your language (Polish and Czech have four, Spanish three). Fill in every one. The
  `Plural-Forms` line in the file's header says which number takes which form.

Some entries carry a note:

    #. Translators: the site's English for this is: That isn't your password.
    msgid "Incorrect password."

The `msgid` there is a sentence of the sign-in library's, which the site shows in other
words. Translate the English in the note, not the `msgid`.

If you are unsure of a sentence, translate it as best you can and put a line starting with
`# ` (hash, space) above the entry saying what you were unsure of. Such notes are kept.

## The Reference Catalog

The sign-in library the site is built on (django-allauth) has its own complete catalog
for each of these languages. The site shows its sentences untranslated by you, beside
yours, so take its vocabulary and its form of address. It is in the installed package:

    python -c "import allauth, pathlib; print(pathlib.Path(allauth.__file__).parent / 'locale')"

and then `<language>/LC_MESSAGES/django.po` under that folder.

## Entries Marked Fuzzy

When the English of a sentence changes, its entry keeps the old translation and gains two
things: a line `#, fuzzy`, and a line starting `#|` with the English it used to have. The
site does not show a fuzzy translation. Correct the translation for the new English, then
delete the `#, fuzzy` line and the `#|` lines.

## Checking Your Work

    python -m pytest tests/test_translations.py

from the repository's root. It needs nothing but the project's Python packages, and it
fails on a placeholder or tag that was lost or invented, a plural form left out, and a
compiled catalog that is out of step.

The site reads `django.mo`, the compiled form of your file, not the `.po` itself. If you
have GNU gettext (`apt install gettext`):

    python update_translations.py

(the file in the repository's root, run from any folder) compiles every language and says
how many sentences each has left. It needs no configuration, database or running site. Commit `django.po` and
`django.mo` together. Without gettext, hand over the `.po` alone and say so: the last check
in the test file will fail until someone compiles it, and that is the only one that may.

To read your work on the pages, run the site locally (`README.md`), restart it after
compiling, and choose your language in the list at the top of any page.

## Looking After The Catalogs

- After any change to the site's English: `python update_translations.py`, and commit what changes under `app/locale/`. It gathers new sentences into every
  language's file, marks changed ones fuzzy, drops ones no longer used, compiles, and
  rebuilds DevLang. `tests/test_translations.py` fails when this was forgotten.
- To add a language: a line in `LANGUAGES` in `app/argonauth/settings.py`, then the same
  command, which creates its file.
- English has no file of this kind. `app/locale/en` only rewords some of the sign-in
  library's sentences; each of those must also have a line in `app/accounts/reworded.py`,
  which is what puts it in the translators' files.

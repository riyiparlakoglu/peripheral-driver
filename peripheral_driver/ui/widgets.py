from gi.repository import Adw, Gtk

from .i18n import _


def row(title, subtitle=""):
    # Device names are not markup; an "&" must not break the label.
    return Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)


def button(label, callback, *classes):
    widget = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    for name in classes:
        widget.add_css_class(name)
    widget.connect("clicked", lambda *_args: callback())
    return widget


class Section(Adw.PreferencesGroup):
    """A group whose rows can be replaced."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.rows = []

    def append(self, widget):
        self.rows.append(widget)
        self.add(widget)
        return widget

    def clear(self):
        for widget in self.rows:
            self.remove(widget)
        self.rows = []


def confirm(parent, heading, body, label, callback):
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("ok", label)
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")
    dialog.connect("response", lambda _dialog, response: response == "ok" and callback())
    dialog.present(parent)
    return dialog

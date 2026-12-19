// The title bar of a vim-peek dialog. :q in vim closes it; the button is for a vim that
// cannot be quit, and ends it like closing a pane would.
// Props: { terminal, title }.

import { View, div } from "gpui-kit";
import { h_flex } from "gpui-base";
import { hc, theme, props } from "herdr";

export default class VimPeekBar extends View {
  render() {
    const t = theme();
    const { terminal, title } = props() ?? {};
    return h_flex()
      .size_full()
      .px(12)
      .gap(8)
      .items_center()
      .bg(t.surface)
      .border_b(1)
      .border_color(t.border)
      .text_size(12)
      .child(div().flex_1().truncate().font_semibold().text_color(t.foreground).child(title ?? "vim"))
      .child(div().flex_none().text_color(t.dim).child("click outside to hide · :q closes"))
      .child(
        div()
          .id("end")
          .flex_none()
          .px(8)
          .py(2)
          .rounded(5)
          .text_color(t.muted)
          .cursor_pointer()
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click(() => hc(["kill", terminal]))
          .child("✕ end vim"),
      );
  }
}

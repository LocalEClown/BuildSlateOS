#include <LayerShellQt/Shell>
#include <LayerShellQt/Window>
#include <QMargins>
#include <QString>
#include <QWindow>
#include <cstdint>
#include <cstring>

namespace {

// C++17 SFINAE helpers so the binary compiles cleanly across all KDE 6
// layer-shell-qt versions regardless of setExclusiveZone vs setExclusionZone.
template <typename T>
auto set_zone_impl(T *w, int32_t zone, int)
    -> decltype(w->setExclusiveZone(zone), void()) {
    w->setExclusiveZone(zone);
}

template <typename T>
auto set_zone_impl(T *w, int32_t zone, long)
    -> decltype(w->setExclusionZone(zone), void()) {
    w->setExclusionZone(zone);
}

inline void set_zone_impl(...) {}

template <typename T>
auto read_zone_impl(T *w, int) -> decltype(w->exclusionZone()) {
    return w->exclusionZone();
}

template <typename T>
auto read_zone_impl(T *w, long) -> decltype(w->exclusiveZone()) {
    return w->exclusiveZone();
}

inline int32_t read_zone_impl(...) {
    return -9999;
}

int to_canonical_layer(LayerShellQt::Window::Layer layer) {
    switch (layer) {
        case LayerShellQt::Window::LayerBackground: return 0;
        case LayerShellQt::Window::LayerBottom:     return 1;
        case LayerShellQt::Window::LayerTop:        return 2;
        case LayerShellQt::Window::LayerOverlay:    return 3;
    }
    return -1;
}

int to_canonical_anchors(LayerShellQt::Window::Anchors anchors) {
    int mask = 0;
    if (anchors.testFlag(LayerShellQt::Window::AnchorTop))    mask |= 1;
    if (anchors.testFlag(LayerShellQt::Window::AnchorBottom)) mask |= 2;
    if (anchors.testFlag(LayerShellQt::Window::AnchorLeft))   mask |= 4;
    if (anchors.testFlag(LayerShellQt::Window::AnchorRight))  mask |= 8;
    return mask;
}

int to_canonical_keyboard(LayerShellQt::Window::KeyboardInteractivity kb) {
    switch (kb) {
        case LayerShellQt::Window::KeyboardInteractivityNone:      return 0;
        case LayerShellQt::Window::KeyboardInteractivityExclusive: return 1;
        case LayerShellQt::Window::KeyboardInteractivityOnDemand:  return 2;
    }
    return -1;
}

}  // namespace

extern "C" {

const char *buildui_helper_version() {
    return "buildui-layershell-0.6.0-phase0";
}

int buildui_use_layer_shell() {
    LayerShellQt::Shell::useLayerShell();
    return 0;
}

int buildui_configure_layer_window(
    void *qwindow_ptr,
    int layer,
    int anchor_mask,
    int keyboard_mode,
    int exclusive_zone,
    const char *scope,
    int margin_top,
    int margin_right,
    int margin_bottom,
    int margin_left
) {
    if (!qwindow_ptr) return -1;
    auto *qwin = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *lw = LayerShellQt::Window::get(qwin);
    if (!lw) return -2;

    LayerShellQt::Window::Layer target_layer;
    switch (layer) {
        case 0: target_layer = LayerShellQt::Window::LayerBackground; break;
        case 1: target_layer = LayerShellQt::Window::LayerBottom;     break;
        case 2: target_layer = LayerShellQt::Window::LayerTop;        break;
        case 3: target_layer = LayerShellQt::Window::LayerOverlay;    break;
        default: return -3;
    }
    lw->setLayer(target_layer);

    LayerShellQt::Window::Anchors anchors;
    if (anchor_mask & 1) anchors |= LayerShellQt::Window::AnchorTop;
    if (anchor_mask & 2) anchors |= LayerShellQt::Window::AnchorBottom;
    if (anchor_mask & 4) anchors |= LayerShellQt::Window::AnchorLeft;
    if (anchor_mask & 8) anchors |= LayerShellQt::Window::AnchorRight;
    lw->setAnchors(anchors);

    LayerShellQt::Window::KeyboardInteractivity kb =
        LayerShellQt::Window::KeyboardInteractivityOnDemand;
    if (keyboard_mode == 0) {
        kb = LayerShellQt::Window::KeyboardInteractivityNone;
    } else if (keyboard_mode == 1) {
        kb = LayerShellQt::Window::KeyboardInteractivityExclusive;
    } else if (keyboard_mode == 2) {
        kb = LayerShellQt::Window::KeyboardInteractivityOnDemand;
    }
    lw->setKeyboardInteractivity(kb);

    set_zone_impl(lw, static_cast<int32_t>(exclusive_zone), 0);
    lw->setMargins(QMargins(margin_left, margin_top, margin_right, margin_bottom));

    if (scope && scope[0] != '\0') {
        lw->setScope(QString::fromUtf8(scope));
    }

    return 0;
}

int buildui_set_keyboard_interactivity(void *qwindow_ptr, int keyboard_mode) {
    if (!qwindow_ptr) return -1;
    auto *qwin = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *lw = LayerShellQt::Window::get(qwin);
    if (!lw) return -2;

    LayerShellQt::Window::KeyboardInteractivity kb =
        LayerShellQt::Window::KeyboardInteractivityOnDemand;
    if (keyboard_mode == 0) {
        kb = LayerShellQt::Window::KeyboardInteractivityNone;
    } else if (keyboard_mode == 1) {
        kb = LayerShellQt::Window::KeyboardInteractivityExclusive;
    }
    lw->setKeyboardInteractivity(kb);
    return 0;
}

int buildui_read_layer_window(
    void *qwindow_ptr,
    int *out_layer,
    int *out_anchors,
    int *out_keyboard,
    int *out_exclusive_zone,
    char *out_scope,
    int scope_buf_len
) {
    if (!qwindow_ptr) return -1;
    auto *qwin = reinterpret_cast<QWindow *>(qwindow_ptr);
    auto *lw = LayerShellQt::Window::get(qwin);
    if (!lw) return -2;

    if (out_layer)          *out_layer = to_canonical_layer(lw->layer());
    if (out_anchors)        *out_anchors = to_canonical_anchors(lw->anchors());
    if (out_keyboard)       *out_keyboard = to_canonical_keyboard(lw->keyboardInteractivity());
    if (out_exclusive_zone) *out_exclusive_zone = static_cast<int>(read_zone_impl(lw, 0));

    if (out_scope && scope_buf_len > 0) {
        const QByteArray utf8 = lw->scope().toUtf8();
        const int copy_len = utf8.size() < (scope_buf_len - 1)
            ? utf8.size()
            : (scope_buf_len - 1);
        std::memcpy(out_scope, utf8.constData(), static_cast<size_t>(copy_len));
        out_scope[copy_len] = '\0';
    }
    return 0;
}

}  // extern "C"

import QtQuick
import QtQuick.Window

Window {
    id: overlayWin
    // CRITICAL: Must start visible: false so overlay_window.py can attach
    // LayerShellQt::Window::LayerOverlay (layer=3) BEFORE win.show() — identical to Phase 0!
    visible: false
    width: 470
    height: 780
    minimumWidth: 420
    minimumHeight: 540
    color: "transparent"
    flags: Qt.FramelessWindowHint | (Qt.platform.os === "windows" ? (Qt.WindowStaysOnTopHint | Qt.Tool) : Qt.Window)
    title: "BuildSlateOS Quick Guide"

    property int guideFocusIdx: 0      // 0: Resume, 1: Controller Diagnostics, 2: Quit Cleanly, 3: Return Home
    property int forceFocusIdx: 0      // 0: Cancel / Keep Playing, 1: Force Close (SIGKILL)

    Connections {
        target: overlay
        function onPadNav(action) {
            if (overlay.mode === "force_close") {
                if (action === "left" || action === "up") {
                    overlayWin.forceFocusIdx = 0
                } else if (action === "right" || action === "down") {
                    overlayWin.forceFocusIdx = 1
                } else if (action === "b") {
                    overlay.sendAction("cancel_force_close")
                } else if (action === "a") {
                    overlay.sendAction(overlayWin.forceFocusIdx === 1 ? "force_close" : "cancel_force_close")
                }
                return
            }

            if (action === "up") {
                overlayWin.guideFocusIdx = (overlayWin.guideFocusIdx + 3) % 4
            } else if (action === "down") {
                overlayWin.guideFocusIdx = (overlayWin.guideFocusIdx + 1) % 4
            } else if (action === "b") {
                overlay.sendAction("resume")
            } else if (action === "a") {
                overlayWin._activateGuideIndex(overlayWin.guideFocusIdx)
            }
        }
    }

    function _activateGuideIndex(idx) {
        if (idx === 0) {
            overlay.sendAction("resume")
        } else if (idx === 1) {
            overlay.sendAction("open_diagnostics")
        } else if (idx === 2) {
            overlay.sendAction("quit_game")
        } else if (idx === 3) {
            overlay.sendAction("return_home")
        }
    }

    Item {
        anchors.fill: parent
        focus: true

        Keys.onPressed: function(event) {
            if (overlay.mode === "force_close") {
                if (event.key === Qt.Key_Left || event.key === Qt.Key_Up) {
                    overlayWin.forceFocusIdx = 0
                    event.accepted = true
                } else if (event.key === Qt.Key_Right || event.key === Qt.Key_Down) {
                    overlayWin.forceFocusIdx = 1
                    event.accepted = true
                } else if (event.key === Qt.Key_Escape) {
                    overlay.sendAction("cancel_force_close")
                    event.accepted = true
                } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                    overlay.sendAction(overlayWin.forceFocusIdx === 1 ? "force_close" : "cancel_force_close")
                    event.accepted = true
                }
                return
            }

            if (event.key === Qt.Key_Up) {
                overlayWin.guideFocusIdx = (overlayWin.guideFocusIdx + 3) % 4
                event.accepted = true
            } else if (event.key === Qt.Key_Down) {
                overlayWin.guideFocusIdx = (overlayWin.guideFocusIdx + 1) % 4
                event.accepted = true
            } else if (event.key === Qt.Key_Escape) {
                overlay.sendAction("resume")
                event.accepted = true
            } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                overlayWin._activateGuideIndex(overlayWin.guideFocusIdx)
                event.accepted = true
            }
        }

        // ---------------- MODE 1: QUICK GUIDE DRAWER (Right-Anchored LayerOverlay) ----------------
        Rectangle {
            id: guideDrawer
            visible: overlay.mode !== "force_close"
            anchors.fill: parent
            radius: 20
            color: "#f2111622"
            border.width: 2
            border.color: overlay.accentColor

            // Top 2-tone BuildSlateOS accent hairline (matches Phase 0 styling)
            Rectangle {
                anchors.top: parent.top
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.margins: 2
                height: 4
                radius: 2
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: overlay.accentColor }
                    GradientStop { position: 1.0; color: overlay.accent2Color }
                }
            }

            Column {
                anchors.fill: parent
                anchors.margins: 24
                spacing: 14

                Text {
                    text: "BUILDSLATEOS QUICK GUIDE"
                    color: overlay.accentColor
                    font.pixelSize: 11
                    font.weight: Font.Bold
                    font.letterSpacing: 1.4
                }

                Column {
                    width: parent.width
                    spacing: 4

                    Text {
                        width: parent.width
                        text: overlay.gameTitle
                        color: "#f8fafc"
                        font.pixelSize: 22
                        font.weight: Font.Bold
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }

                    Text {
                        width: parent.width
                        text: (overlay.gameSource.length > 0 ? (overlay.gameSource + "  \u00b7  ") : "")
                              + "Overlay Active"
                        color: "#94a3b8"
                        font.pixelSize: 12
                    }
                }

                // Exclusive input isolation & pause status box
                Rectangle {
                    width: parent.width
                    height: lockCol.implicitHeight + 20
                    radius: 12
                    color: "#18ffffff"
                    border.width: 1
                    border.color: "#33ffffff"

                    Column {
                        id: lockCol
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 10
                        spacing: 4

                        Text {
                            width: parent.width
                            text: (overlay.grabActive
                                   ? "\u2713 Exclusive Controller Grab (EVIOCGRAB) — game receives zero pad input"
                                   : "Controller Grab: fallback mode")
                            color: overlay.grabActive ? "#4ade80" : "#fbbf24"
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap
                        }

                        Text {
                            width: parent.width
                            text: overlay.gamePaused
                                  ? "\u2713 Game Processes Paused (SIGSTOP) — restored on close or crash"
                                  : "Game running live (controller isolated via EVIOCGRAB)"
                            color: "#cbd5e1"
                            font.pixelSize: 11
                            wrapMode: Text.WordWrap
                        }

                        Text {
                            width: parent.width
                            text: overlay.layerSummary
                            color: "#94a3b8"
                            font.pixelSize: 10
                            wrapMode: Text.WrapAnywhere
                        }
                    }
                }

                // Hold-Select progress bar (if user is holding Select while overlay open)
                Rectangle {
                    visible: overlay.holdProgress > 0.01
                    width: parent.width
                    height: 36
                    radius: 10
                    color: "#22ef4444"
                    border.width: 1
                    border.color: "#ef4444"

                    Rectangle {
                        anchors.left: parent.left
                        anchors.top: parent.top
                        anchors.bottom: parent.bottom
                        width: parent.width * Math.min(1.0, Math.max(0.0, overlay.holdProgress))
                        radius: 10
                        color: "#55ef4444"
                    }

                    Text {
                        anchors.centerIn: parent
                        text: "Keep holding Select to quit game\u2026"
                        color: "#fecaca"
                        font.pixelSize: 12
                        font.weight: Font.Bold
                    }
                }

                // Menu Actions (0..3)
                Column {
                    width: parent.width
                    spacing: 10

                    Repeater {
                        model: [
                            { idx: 0, title: "Resume Game", sub: "Release controller grab & unpause immediately (B / Guide)", danger: false },
                            { idx: 1, title: "Controller Diagnostics", sub: "Inspect devices, live buttons, evdev nodes & Guide chord", danger: false },
                            { idx: 2, title: "Quit Game Cleanly", sub: "Send clean close / SIGTERM (shows Force Close if stuck)", danger: true },
                            { idx: 3, title: "Return to BuildSlateOS Home", sub: "Resume game in background & focus launcher window", danger: false }
                        ]

                        delegate: Rectangle {
                            required property var modelData
                            readonly property bool focused: overlayWin.guideFocusIdx === modelData.idx

                            width: guideDrawer.width - 48
                            height: 60
                            radius: 14
                            color: focused
                                   ? (modelData.danger ? "#e6ef4444" : overlay.accentColor)
                                   : "#16ffffff"
                            border.width: focused ? 2 : 1
                            border.color: focused ? "#ffffff" : "#26ffffff"

                            Column {
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.margins: 14
                                spacing: 2

                                Text {
                                    text: modelData.title
                                    color: focused ? "#090c12" : "#f8fafc"
                                    font.pixelSize: 15
                                    font.weight: Font.Bold
                                }

                                Text {
                                    width: parent.width
                                    text: modelData.sub
                                    color: focused ? "#1e293b" : "#94a3b8"
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onEntered: overlayWin.guideFocusIdx = modelData.idx
                                onClicked: overlayWin._activateGuideIndex(modelData.idx)
                            }
                        }
                    }
                }

                Item { width: 1; height: 2 }

                Text {
                    width: parent.width
                    text: "Guide Chord: " + overlay.guideChordLabel
                          + "  \u00b7  " + (overlay.fallbackEnabled ? ("Fallback: " + overlay.fallbackChordLabel) : "Fallback: Disabled")
                          + "  \u00b7  Hold Select (" + overlay.holdSeconds.toFixed(1) + "s): Quit Game"
                    color: "#94a3b8"
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
        }

        // ---------------- MODE 2: FORCE CLOSE PROMPT (Same Proven LayerOverlay Drawer) ----------------
        Rectangle {
            id: forceCard
            visible: overlay.mode === "force_close"
            anchors.fill: parent
            radius: 20
            color: "#f5131722"
            border.width: 2
            border.color: "#f87171"

            Column {
                id: forceCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: 24
                spacing: 16

                Text {
                    text: "GAME NOT RESPONDING TO CLEAN QUIT"
                    color: "#f87171"
                    font.pixelSize: 11
                    font.weight: Font.Bold
                    font.letterSpacing: 1.3
                }

                Text {
                    width: parent.width
                    text: "Force close " + overlay.gameTitle + "?"
                    color: "#f8fafc"
                    font.pixelSize: 23
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                }

                Text {
                    width: parent.width
                    text: "The game did not exit after clean window-close / SIGTERM. Force closing will immediately kill only this game's processes (never Steam or KDE) and return controller focus to BuildSlateOS."
                    color: "#cbd5e1"
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }

                Column {
                    width: parent.width
                    spacing: 10

                    Rectangle {
                        width: parent.width
                        height: 48
                        radius: 12
                        color: overlayWin.forceFocusIdx === 0 ? overlay.accentColor : "#1effffff"
                        border.width: overlayWin.forceFocusIdx === 0 ? 2 : 1
                        border.color: overlayWin.forceFocusIdx === 0 ? "#ffffff" : "#33ffffff"

                        Text {
                            anchors.centerIn: parent
                            text: "Keep Playing (B)"
                            color: overlayWin.forceFocusIdx === 0 ? "#090c12" : "#f8fafc"
                            font.pixelSize: 14
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: overlayWin.forceFocusIdx = 0
                            onClicked: overlay.sendAction("cancel_force_close")
                        }
                    }

                    Rectangle {
                        width: parent.width
                        height: 48
                        radius: 12
                        color: overlayWin.forceFocusIdx === 1 ? "#ef4444" : "#33ef4444"
                        border.width: overlayWin.forceFocusIdx === 1 ? 2 : 1
                        border.color: overlayWin.forceFocusIdx === 1 ? "#ffffff" : "#f87171"

                        Text {
                            anchors.centerIn: parent
                            text: "Force Close (A)"
                            color: "#ffffff"
                            font.pixelSize: 14
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: overlayWin.forceFocusIdx = 1
                            onClicked: overlay.sendAction("force_close")
                        }
                    }
                }
            }
        }
    }
}

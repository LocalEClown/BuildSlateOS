import QtQuick

Column {
    id: panel
    property bool open: false
    property int focusIdx: 0
    signal scrollRequested(int deltaY)

    width: parent ? parent.width : 720
    spacing: 12
    signal requestControllerSettings()

    readonly property int presetCount: shell.guideChordPresets ? shell.guideChordPresets.length : 0
    readonly property int totalActions: 1 + presetCount + 5

    function handlePadAction(action) {
        if (!open)
            return
        if (action === "left") {
            focusIdx = (focusIdx + totalActions - 1) % totalActions
        } else if (action === "right") {
            focusIdx = (focusIdx + 1) % totalActions
        } else if (action === "up") {
            panel.scrollRequested(-130)
        } else if (action === "down") {
            panel.scrollRequested(130)
        } else if (action === "a") {
            activateFocusIndex(focusIdx)
        }
    }

    function activateFocusIndex(idx) {
        if (idx === 0) {
            panel.requestControllerSettings()
            return
        }
        var pIdx = idx - 1
        var presets = shell.guideChordPresets || []
        if (pIdx >= 0 && pIdx < presets.length) {
            shell.setGuideChordPreset(presets[pIdx].tokens)
            return
        }
        var rest = pIdx - presets.length
        if (rest === 0) {
            if (shell.recordingGuideChord) {
                shell.cancelGuideChordRecording()
            } else {
                shell.startGuideChordRecording()
            }
        } else if (rest === 1) {
            shell.setFallbackEnabled(!shell.fallbackEnabled)
        } else if (rest === 2) {
            var modes = ["auto", "both", "grab_only"]
            var cur = modes.indexOf(shell.overlayGrabMode)
            shell.setOverlayGrabMode(modes[(cur + 1) % modes.length])
        } else if (rest === 3) {
            shell.simulateOverlayCrashTest()
        } else if (rest === 4) {
            shell.refreshControllerDiagnostics()
        }
    }

    // 0. Prominent Top Button to Open Controller Settings (Remapping, 8BitDo Mode, Guide/Fallback Chords)
    Rectangle {
        width: parent.width
        height: 44
        radius: 12
        color: panel.focusIdx === 0 ? shell.accentColor : "#226ee7ff"
        border.width: panel.focusIdx === 0 ? 2 : 1
        border.color: panel.focusIdx === 0 ? "#ffffff" : shell.accentColor

        Row {
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 14
            spacing: 10

            Text {
                width: parent.width - 140
                anchors.verticalCenter: parent.verticalCenter
                text: "Controller Settings  \u00b7  8BitDo Nintendo Swap, Button Remapping, Chords & Hold-Select"
                color: panel.focusIdx === 0 ? "#090c12" : shell.fgColor
                font.pixelSize: 12
                font.weight: Font.Bold
                elide: Text.ElideRight
            }

            Text {
                width: 128
                anchors.verticalCenter: parent.verticalCenter
                horizontalAlignment: Text.AlignRight
                text: "Open Settings (A) >"
                color: panel.focusIdx === 0 ? "#090c12" : shell.accentColor
                font.pixelSize: 12
                font.weight: Font.Bold
            }
        }

        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                panel.focusIdx = 0
                panel.requestControllerSettings()
            }
        }
    }

    // 0b. Last Overlay Error Banner (Phase 2.2: exact exit code + stderr for screenshots without a terminal)
    Rectangle {
        visible: shell.hasOverlayError
        width: parent.width
        height: ovErrCol.implicitHeight + 24
        radius: 12
        color: "#2a200a0a"
        border.width: 2
        border.color: "#f87171"

        Column {
            id: ovErrCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 8

            Row {
                width: parent.width
                spacing: 10

                Text {
                    width: parent.width - 96
                    text: "LAST OVERLAY ERROR  (Exit Code: " + shell.lastOverlayExitCode + ")"
                    color: "#fca5a5"
                    font.pixelSize: 12
                    font.weight: Font.Bold
                    font.letterSpacing: 0.8
                    anchors.verticalCenter: parent.verticalCenter
                    elide: Text.ElideRight
                }

                Rectangle {
                    width: 84
                    height: 24
                    radius: 7
                    color: "#33f87171"
                    border.width: 1
                    border.color: "#f87171"

                    Text {
                        anchors.centerIn: parent
                        text: "Clear Error"
                        color: "#fecaca"
                        font.pixelSize: 10
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: shell.clearLastOverlayError()
                    }
                }
            }

            Rectangle {
                width: parent.width
                height: Math.min(130, Math.max(46, ovErrTxt.implicitHeight + 14))
                radius: 8
                color: Qt.rgba(0, 0, 0, 0.38)
                border.width: 1
                border.color: "#66f87171"
                clip: true

                Flickable {
                    anchors.fill: parent
                    anchors.margins: 7
                    contentWidth: width
                    contentHeight: ovErrTxt.implicitHeight
                    clip: true

                    Text {
                        id: ovErrTxt
                        width: parent.width
                        text: shell.lastOverlayError
                        color: "#fecaca"
                        font.family: "monospace"
                        font.pixelSize: 10
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }
        }
    }

    // 1. Steam Virtual Gamepad + Active Nodes + Grab Status Banner
    Rectangle {
        width: parent.width
        height: summaryCol.implicitHeight + 24
        radius: 12
        color: shell.baseColor
        border.width: 1
        border.color: shell.glassBorderColor

        Column {
            id: summaryCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 6

            Row {
                width: parent.width
                spacing: 10

                Text {
                    text: "EVDEV INPUT & STEAM VIRTUAL GAMEPAD STATUS"
                    color: shell.accentColor
                    font.pixelSize: 12
                    font.weight: Font.Bold
                    font.letterSpacing: 1.0
                    anchors.verticalCenter: parent.verticalCenter
                }

                Rectangle {
                    height: 22
                    width: steamBadgeTxt.implicitWidth + 16
                    radius: 11
                    color: shell.steamVirtualPresent ? "#33fbbf24" : "#224ade80"
                    border.width: 1
                    border.color: shell.steamVirtualPresent ? "#fbbf24" : "#4ade80"
                    anchors.verticalCenter: parent.verticalCenter

                    Text {
                        id: steamBadgeTxt
                        anchors.centerIn: parent
                        text: shell.steamVirtualPresent
                              ? "Steam Virtual Pad: PRESENT (Isolated)"
                              : "Steam Virtual Pad: Not Detected"
                        color: shell.steamVirtualPresent ? "#fde68a" : "#86efac"
                        font.pixelSize: 11
                        font.weight: Font.Bold
                    }
                }
            }

            Text {
                width: parent.width
                text: "Steam Virtual Details: " + shell.steamVirtualSummary
                color: shell.fgColor
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            Text {
                width: parent.width
                text: "Active Device Node(s) Read: " + shell.activeEvdevNodes
                color: shell.fg2Color
                font.pixelSize: 11
                font.family: "monospace"
                wrapMode: Text.WrapAnywhere
            }

            Row {
                width: parent.width
                spacing: 12

                Text {
                    text: "EVIOCGRAB Exclusive Lock: " + (shell.grabActive ? "ENGAGED" : "Released (normal)")
                    color: shell.grabActive ? "#4ade80" : shell.fg2Color
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }

                Text {
                    text: "\u00b7  Overlay Layer: " + shell.overlayLayerStatus
                    color: shell.fg2Color
                    font.pixelSize: 11
                }
            }

            Text {
                width: parent.width
                text: "Guide Button (BTN_MODE / Home) Event Received: " + shell.guideEventDetail
                color: shell.guideEventReceived ? "#4ade80" : "#fbbf24"
                font.pixelSize: 11
                font.weight: Font.Bold
                wrapMode: Text.WordWrap
            }

            Repeater {
                model: shell.controllerPermissionErrors
                delegate: Text {
                    required property string modelData
                    width: summaryCol.width
                    text: "Permission warning: " + modelData + " (ensure your user is in the 'input' group)"
                    color: "#f87171"
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
        }
    }

    // 2. Every Detected Controller (Name, Connection Type, Mode, Device Node)
    Rectangle {
        width: parent.width
        height: devCol.implicitHeight + 24
        radius: 12
        color: shell.baseColor
        border.width: 1
        border.color: shell.glassBorderColor

        Column {
            id: devCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 8

            Text {
                text: "DETECTED CONTROLLERS (" + (shell.controllerDevices ? shell.controllerDevices.length : 0) + ")"
                color: shell.accentColor
                font.pixelSize: 12
                font.weight: Font.Bold
                font.letterSpacing: 1.0
            }

            Text {
                visible: !shell.controllerDevices || shell.controllerDevices.length === 0
                width: parent.width
                text: "No gamepads detected yet on /dev/input/event*. Plug in a USB/2.4GHz controller or pair Bluetooth, then press Refresh Devices."
                color: shell.fg2Color
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            Repeater {
                model: shell.controllerDevices
                delegate: Rectangle {
                    required property var modelData
                    width: devCol.width
                    height: dRow.implicitHeight + 16
                    radius: 10
                    color: modelData.isSteamVirtual ? "#18fbbf24" : shell.glassColor
                    border.width: 1
                    border.color: modelData.grabbed
                                  ? "#4ade80"
                                  : (modelData.isSteamVirtual ? "#88fbbf24" : shell.glassBorderColor)

                    Column {
                        id: dRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 8
                        spacing: 3

                        Row {
                            width: parent.width
                            spacing: 8

                            Text {
                                text: modelData.name || "Unknown Controller"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }

                            Text {
                                text: "[" + (modelData.mode || "HID") + "]"
                                color: modelData.isSteamVirtual ? "#fbbf24" : shell.accentColor
                                font.pixelSize: 11
                                font.weight: Font.Bold
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                visible: Boolean(modelData.grabbed)
                                text: "EVIOCGRAB"
                                color: "#4ade80"
                                font.pixelSize: 10
                                font.weight: Font.Bold
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }

                        Text {
                            width: parent.width
                            text: "Node: " + modelData.path
                                  + "  \u00b7  Connection: " + modelData.connection
                                  + "  \u00b7  VID:PID " + modelData.vidPid
                                  + "  \u00b7  Reader: " + (modelData.readable ? "evdev active" : ("unreadable: " + modelData.error))
                            color: modelData.readable ? shell.fg2Color : "#f87171"
                            font.pixelSize: 11
                            font.family: "monospace"
                            wrapMode: Text.WrapAnywhere
                        }

                        Text {
                            visible: Boolean(modelData.axisSummary && modelData.axisSummary.length > 0)
                            width: parent.width
                            text: "Resolved Axes: " + (modelData.axisSummary || "")
                            color: shell.accentColor
                            font.pixelSize: 10
                            font.family: "monospace"
                            wrapMode: Text.WrapAnywhere
                        }
                    }
                }
            }
        }
    }

    // 3. Live Button & Axis Telemetry + Event Feed
    Rectangle {
        width: parent.width
        height: liveCol.implicitHeight + 24
        radius: 12
        color: shell.baseColor
        border.width: 1
        border.color: shell.glassBorderColor

        Column {
            id: liveCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 8

            Text {
                text: "LIVE BUTTONS, AXES & EVENT LOG"
                color: shell.accentColor
                font.pixelSize: 12
                font.weight: Font.Bold
                font.letterSpacing: 1.0
            }

            // Live Button Pills
            Flow {
                width: parent.width
                spacing: 6

                Repeater {
                    model: [
                        { tok: "a", lbl: "A" },
                        { tok: "b", lbl: "B" },
                        { tok: "x", lbl: "X" },
                        { tok: "y", lbl: "Y" },
                        { tok: "lb", lbl: "LB" },
                        { tok: "rb", lbl: "RB" },
                        { tok: "lt", lbl: "LT" },
                        { tok: "rt", lbl: "RT" },
                        { tok: "select", lbl: "Select" },
                        { tok: "start", lbl: "Start" },
                        { tok: "guide", lbl: "Guide" },
                        { tok: "l3", lbl: "L3" },
                        { tok: "r3", lbl: "R3" },
                        { tok: "up", lbl: "Up" },
                        { tok: "down", lbl: "Down" },
                        { tok: "left", lbl: "Left" },
                        { tok: "right", lbl: "Right" }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool isDown: shell.controllerPressedButtons.indexOf(modelData.tok) >= 0
                        height: 24
                        width: bTxt.implicitWidth + 14
                        radius: 6
                        color: isDown ? shell.accentColor : shell.glassColor
                        border.width: 1
                        border.color: isDown ? "#ffffff" : shell.glassBorderColor

                        Text {
                            id: bTxt
                            anchors.centerIn: parent
                            text: modelData.lbl
                            color: isDown ? "#090c12" : shell.fg2Color
                            font.pixelSize: 11
                            font.weight: isDown ? Font.Bold : Font.Medium
                        }
                    }
                }
            }

            // Live Stick & Trigger Axis Readout
            Text {
                width: parent.width
                text: {
                    var ax = shell.controllerAxes || {}
                    var fmt = function(v) { return (v !== undefined ? Number(v).toFixed(2) : "0.00") }
                    return "Left Stick (" + fmt(ax.lx) + ", " + fmt(ax.ly) + ")   |   "
                         + "Right Stick (" + fmt(ax.rx) + ", " + fmt(ax.ry) + ")   |   "
                         + "LT " + fmt(ax.lt) + "   RT " + fmt(ax.rt)
                }
                color: shell.fgColor
                font.pixelSize: 11
                font.family: "monospace"
                wrapMode: Text.WordWrap
            }

            // Rolling Live Event Stream (always includes raw EV_KEY / EV_ABS code beside each event)
            Text {
                width: parent.width
                text: "Live Event Stream  [time]  node  CONTROL  [raw evdev code] = value"
                color: shell.fg2Color
                font.pixelSize: 10
                font.family: "monospace"
            }

            Rectangle {
                width: parent.width
                height: 134
                radius: 8
                color: Qt.rgba(0, 0, 0, 0.28)
                border.width: 1
                border.color: shell.glassBorderColor
                clip: true

                ListView {
                    id: evListView
                    anchors.fill: parent
                    anchors.margins: 6
                    model: shell.controllerEvents
                    clip: true
                    spacing: 2

                    delegate: Text {
                        required property var modelData
                        width: evListView.width
                        text: "[" + modelData.time + "] " + modelData.node + "  "
                              + modelData.control + "  [" + modelData.code + "] = " + modelData.value
                        color: shell.fgColor
                        font.pixelSize: 10
                        font.family: "monospace"
                        elide: Text.ElideRight
                    }
                }

                Text {
                    visible: !shell.controllerEvents || shell.controllerEvents.length === 0
                    anchors.centerIn: parent
                    text: "Press any button or move any stick on your controller to inspect live evdev events…"
                    color: shell.fg2Color
                    font.pixelSize: 11
                }
            }
        }
    }

    // 4. Remappable Guide Chord, Guaranteed Fallback, Overlay Grab Mode & Crash Test
    Rectangle {
        width: parent.width
        height: remapCol.implicitHeight + 24
        radius: 12
        color: shell.baseColor
        border.width: 1
        border.color: shell.glassBorderColor

        Column {
            id: remapCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 12
            spacing: 10

            Text {
                text: "QUICK GUIDE CHORD, ISOLATION & CRASH SAFETY"
                color: shell.accentColor
                font.pixelSize: 12
                font.weight: Font.Bold
                font.letterSpacing: 1.0
            }

            Text {
                width: parent.width
                text: "Active Guide Chord: " + shell.guideChordLabel
                      + "   \u00b7   Fallback (" + shell.fallbackChordLabel + "): " + (shell.fallbackEnabled ? "Enabled" : "Disabled")
                      + "   \u00b7   Hold Select: " + shell.quitHoldSeconds.toFixed(1) + "s"
                      + "   \u00b7   Layout: " + (shell.faceLayoutMode === "nintendo" ? "Nintendo Swap" : "Auto")
                color: shell.fgColor
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            // Preset Chord Buttons (indices 1..N)
            Flow {
                width: parent.width
                spacing: 8

                Repeater {
                    model: shell.guideChordPresets
                    delegate: Rectangle {
                        required property var modelData
                        required property int index
                        readonly property int actionIdx: 1 + index
                        readonly property bool isPadFocused: panel.focusIdx === actionIdx
                        height: 30
                        width: pTxt.implicitWidth + 20
                        radius: 15
                        color: modelData.active ? shell.accentColor : shell.glassColor
                        border.width: isPadFocused ? 2 : 1
                        border.color: isPadFocused ? "#ffffff" : (modelData.active ? shell.accentColor : shell.glassBorderColor)

                        Text {
                            id: pTxt
                            anchors.centerIn: parent
                            text: modelData.label
                            color: modelData.active ? "#090c12" : shell.fgColor
                            font.pixelSize: 11
                            font.weight: modelData.active ? Font.Bold : Font.Medium
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                panel.focusIdx = actionIdx
                                shell.setGuideChordPreset(modelData.tokens)
                            }
                        }
                    }
                }
            }

            // Custom Capture, Fallback Toggle, Overlay Grab Mode, Crash Test & Refresh (indices 1+N .. 1+N+4)
            Flow {
                id: actionFlow
                width: parent.width
                spacing: 8
                readonly property int baseIdx: 1 + (shell.guideChordPresets ? shell.guideChordPresets.length : 0)

                // Record Custom Chord (+0)
                Rectangle {
                    readonly property bool isPadFocused: panel.focusIdx === actionFlow.baseIdx
                    height: 32
                    width: recTxt.implicitWidth + 22
                    radius: 10
                    color: shell.recordingGuideChord ? "#e6fbbf24" : shell.glassColor
                    border.width: isPadFocused ? 2 : 1
                    border.color: isPadFocused ? "#ffffff" : shell.accentColor

                    Text {
                        id: recTxt
                        anchors.centerIn: parent
                        text: shell.recordingGuideChord
                              ? (shell.recordingChordPreview.length > 0
                                 ? ("Release to save: " + shell.recordingChordPreview)
                                 : "Hold custom button(s) on pad… (B to cancel)")
                              : "Record Custom Chord"
                        color: shell.recordingGuideChord ? "#090c12" : shell.fgColor
                        font.pixelSize: 11
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            panel.focusIdx = actionFlow.baseIdx
                            panel.activateFocusIndex(panel.focusIdx)
                        }
                    }
                }

                // Fallback Chord Toggle (+1)
                Rectangle {
                    readonly property bool isPadFocused: panel.focusIdx === (actionFlow.baseIdx + 1)
                    height: 32
                    width: fbBtnTxt.implicitWidth + 22
                    radius: 10
                    color: shell.glassColor
                    border.width: isPadFocused ? 2 : 1
                    border.color: isPadFocused ? "#ffffff" : (shell.fallbackEnabled ? "#4ade80" : "#f87171")

                    Text {
                        id: fbBtnTxt
                        anchors.centerIn: parent
                        text: "Fallback " + shell.fallbackChordLabel + ": " + (shell.fallbackEnabled ? "ON" : "OFF")
                        color: shell.fgColor
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            panel.focusIdx = actionFlow.baseIdx + 1
                            panel.activateFocusIndex(panel.focusIdx)
                        }
                    }
                }

                // Overlay Isolation Mode Cycle (+2)
                Rectangle {
                    readonly property bool isPadFocused: panel.focusIdx === (actionFlow.baseIdx + 2)
                    height: 32
                    width: grabModeTxt.implicitWidth + 22
                    radius: 10
                    color: shell.glassColor
                    border.width: isPadFocused ? 2 : 1
                    border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                    Text {
                        id: grabModeTxt
                        anchors.centerIn: parent
                        text: "Overlay Isolation: "
                              + (shell.overlayGrabMode === "grab_only"
                                 ? "EVIOCGRAB Only"
                                 : (shell.overlayGrabMode === "both" ? "Grab + SIGSTOP" : "Auto (Grab + Safe Pause)"))
                        color: shell.fgColor
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            panel.focusIdx = actionFlow.baseIdx + 2
                            panel.activateFocusIndex(panel.focusIdx)
                        }
                    }
                }

                // Crash Recovery Self-Test (+3)
                Rectangle {
                    readonly property bool isPadFocused: panel.focusIdx === (actionFlow.baseIdx + 3)
                    height: 32
                    width: crashTxt.implicitWidth + 22
                    radius: 10
                    color: shell.glassColor
                    border.width: isPadFocused ? 2 : 1
                    border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                    Text {
                        id: crashTxt
                        anchors.centerIn: parent
                        text: "Test Crash Recovery"
                        color: shell.fgColor
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            panel.focusIdx = actionFlow.baseIdx + 3
                            panel.activateFocusIndex(panel.focusIdx)
                        }
                    }
                }

                // Refresh Devices (+4)
                Rectangle {
                    readonly property bool isPadFocused: panel.focusIdx === (actionFlow.baseIdx + 4)
                    height: 32
                    width: refDevTxt.implicitWidth + 22
                    radius: 10
                    color: shell.glassColor
                    border.width: isPadFocused ? 2 : 1
                    border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                    Text {
                        id: refDevTxt
                        anchors.centerIn: parent
                        text: "Refresh Devices"
                        color: shell.fgColor
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            panel.focusIdx = actionFlow.baseIdx + 4
                            panel.activateFocusIndex(panel.focusIdx)
                        }
                    }
                }
            }
        }
    }
}

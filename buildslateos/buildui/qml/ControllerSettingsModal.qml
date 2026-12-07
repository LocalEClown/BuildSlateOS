import QtQuick

Item {
    id: root
    property bool open: false
    // Rows:
    //   0: 8BitDo / Face Layout Mode (Auto vs Nintendo Swap)
    //   1: Guide Chord Preset Cycle
    //   2: Record Custom Guide Chord
    //   3: Fallback Chord Enable/Disable
    //   4: Fallback Chord Preset Cycle
    //   5: Hold-Select Quit Duration (- / +)
    //   6: Pause Game Tree on Quick Guide (On / Off)
    //   7..(7+remapCount-1): Button Remap Capture rows
    //   7+remapCount: Reset All Remaps
    //   8+remapCount: Close
    property int focusRow: 0
    signal closeRequested()

    visible: open
    anchors.fill: parent
    z: 92
    focus: visible

    readonly property int remapCount: shell.buttonRemapRows ? shell.buttonRemapRows.length : 0
    readonly property int resetRow: 7 + remapCount
    readonly property int closeRow: 8 + remapCount
    readonly property int totalRows: 9 + remapCount
    readonly property bool isCapturing: shell.recordingGuideChord || shell.recordingRemapTarget.length > 0

    onOpenChanged: {
        if (open) {
            focusRow = 0
            settingsFlick.contentY = 0
        } else {
            if (shell.recordingGuideChord) shell.cancelGuideChordRecording()
            if (shell.recordingRemapTarget.length > 0) shell.cancelButtonRemapCapture()
        }
    }

    function _ensureRowVisible() {
        var estY = focusRow * 44
        if (estY < settingsFlick.contentY) {
            settingsFlick.contentY = Math.max(0, estY - 24)
        } else if (estY + 64 > settingsFlick.contentY + settingsFlick.height) {
            var maxY = Math.max(0, settingsFlick.contentHeight - settingsFlick.height)
            settingsFlick.contentY = Math.min(maxY, estY - settingsFlick.height + 90)
        }
    }

    function _cycleGuidePreset(delta) {
        var presets = shell.guideChordPresets || []
        if (!presets.length) return
        var cur = 0
        for (var i = 0; i < presets.length; i++) {
            if (presets[i].active) { cur = i; break }
        }
        var nxt = (cur + delta + presets.length) % presets.length
        shell.setGuideChordPreset(presets[nxt].tokens)
    }

    function _cycleFallbackPreset(delta) {
        var presets = shell.fallbackChordPresets || []
        if (!presets.length) return
        var cur = 0
        for (var i = 0; i < presets.length; i++) {
            if (presets[i].active) { cur = i; break }
        }
        var nxt = (cur + delta + presets.length) % presets.length
        shell.setFallbackChordPreset(presets[nxt].tokens)
    }

    function _stepHoldSeconds(delta) {
        var cur = Number(shell.quitHoldSeconds || 2.5)
        var nxt = Math.round((cur + delta) * 10) / 10
        if (nxt < 0.5) nxt = 0.5
        if (nxt > 5.0) nxt = 5.0
        shell.setQuitHoldSeconds(nxt)
    }

    function _activateRow(row, dirDelta) {
        if (row === 0) {
            shell.setFaceLayoutMode(shell.faceLayoutMode === "nintendo" ? "auto" : "nintendo")
        } else if (row === 1) {
            root._cycleGuidePreset(dirDelta !== 0 ? dirDelta : 1)
        } else if (row === 2) {
            if (shell.recordingGuideChord) {
                shell.cancelGuideChordRecording()
            } else {
                shell.startGuideChordRecording()
            }
        } else if (row === 3) {
            shell.setFallbackEnabled(!shell.fallbackEnabled)
        } else if (row === 4) {
            root._cycleFallbackPreset(dirDelta !== 0 ? dirDelta : 1)
        } else if (row === 5) {
            if (dirDelta !== 0) {
                root._stepHoldSeconds(dirDelta * 0.5)
            } else {
                var nxt = shell.quitHoldSeconds + 0.5
                if (nxt > 4.0) nxt = 1.0
                shell.setQuitHoldSeconds(nxt)
            }
        } else if (row === 6) {
            shell.setPauseGameOnOverlay(!shell.pauseGameOnOverlay)
        } else if (row >= 7 && row < 7 + remapCount) {
            var item = shell.buttonRemapRows[row - 7]
            if (item) {
                if (shell.recordingRemapTarget === item.id) {
                    shell.cancelButtonRemapCapture()
                } else {
                    shell.startButtonRemapCapture(item.id)
                }
            }
        } else if (row === resetRow) {
            shell.resetAllButtonRemaps()
        } else if (row === closeRow) {
            root.closeRequested()
        }
    }

    function _handleAction(action) {
        if (root.isCapturing) {
            if (action === "b") {
                if (shell.recordingGuideChord) shell.cancelGuideChordRecording()
                if (shell.recordingRemapTarget.length > 0) shell.cancelButtonRemapCapture()
            }
            return
        }
        if (action === "b") {
            root.closeRequested()
            return
        }
        if (action === "up") {
            root.focusRow = (root.focusRow + root.totalRows - 1) % root.totalRows
            root._ensureRowVisible()
        } else if (action === "down") {
            root.focusRow = (root.focusRow + 1) % root.totalRows
            root._ensureRowVisible()
        } else if (action === "left") {
            if (root.focusRow <= 6) {
                root._activateRow(root.focusRow, -1)
            }
        } else if (action === "right") {
            if (root.focusRow <= 6) {
                root._activateRow(root.focusRow, 1)
            }
        } else if (action === "x") {
            if (root.focusRow >= 7 && root.focusRow < 7 + root.remapCount) {
                var it = shell.buttonRemapRows[root.focusRow - 7]
                if (it) shell.clearSingleButtonRemap(it.id)
            }
        } else if (action === "a") {
            root._activateRow(root.focusRow, 0)
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.open)
                return
            root._handleAction(action)
        }
    }

    Keys.onEscapePressed: root._handleAction("b")
    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Up) {
            root._handleAction("up")
            event.accepted = true
        } else if (event.key === Qt.Key_Down) {
            root._handleAction("down")
            event.accepted = true
        } else if (event.key === Qt.Key_Left) {
            root._handleAction("left")
            event.accepted = true
        } else if (event.key === Qt.Key_Right) {
            root._handleAction("right")
            event.accepted = true
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root._handleAction("a")
            event.accepted = true
        } else if (event.key === Qt.Key_X) {
            root._handleAction("x")
            event.accepted = true
        } else if (event.key === Qt.Key_Backspace) {
            root._handleAction("b")
            event.accepted = true
        }
    }

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.03, 0.06, 0.86)
        MouseArea {
            anchors.fill: parent
            onClicked: {
                if (!root.isCapturing) root.closeRequested()
            }
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 72, 820)
        height: Math.min(parent.height - 56, 740)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            anchors.fill: parent
            anchors.margins: 24
            spacing: 12

            // Header
            Row {
                width: parent.width
                spacing: 12

                Column {
                    width: parent.width - 120
                    spacing: 2
                    Text {
                        text: "Controller Settings"
                        color: shell.fgColor
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                    Text {
                        text: "8BitDo Layout Swap, Guide/Fallback Chords, Hold-Select & Button Remapping"
                        color: shell.accentColor
                        font.pixelSize: 12
                    }
                }

                Rectangle {
                    width: 108
                    height: 36
                    radius: 10
                    color: root.focusRow === root.closeRow ? shell.accentColor : shell.glassColor
                    border.width: root.focusRow === root.closeRow ? 2 : 1
                    border.color: root.focusRow === root.closeRow ? "#ffffff" : shell.glassBorderColor
                    anchors.verticalCenter: parent.verticalCenter

                    Text {
                        anchors.centerIn: parent
                        text: "Close (B)"
                        color: root.focusRow === root.closeRow ? "#090c12" : shell.fgColor
                        font.pixelSize: 12
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.closeRequested()
                    }
                }
            }

            Rectangle { width: parent.width; height: 1; color: shell.glassBorderColor }

            // Scrollable Settings Body
            Flickable {
                id: settingsFlick
                width: parent.width
                height: parent.height - 102
                contentWidth: width
                contentHeight: bodyCol.implicitHeight + 16
                clip: true
                boundsBehavior: Flickable.StopAtBounds

                Column {
                    id: bodyCol
                    width: parent.width
                    spacing: 8

                    // Row 0: 8BitDo / Face Button Layout Swap
                    Rectangle {
                        readonly property bool focused: root.focusRow === 0
                        width: parent.width
                        height: 46
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 12

                            Text {
                                width: parent.width * 0.50
                                anchors.verticalCenter: parent.verticalCenter
                                text: "8BitDo / Face Button Layout"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }

                            Text {
                                width: parent.width * 0.50 - 12
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: shell.faceLayoutMode === "nintendo"
                                      ? "Nintendo Swap (A\u2194B, X\u2194Y)"
                                      : "Auto / Standard (Xbox Positional)"
                                color: shell.accentColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 0; root._activateRow(0, 1) }
                        }
                    }

                    // Row 1: Guide Chord Preset
                    Rectangle {
                        readonly property bool focused: root.focusRow === 1
                        width: parent.width
                        height: 46
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 12

                            Text {
                                width: parent.width * 0.48
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Primary Guide Chord (Preset)"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }

                            Text {
                                width: parent.width * 0.52 - 12
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: "<  " + shell.guideChordLabel + "  >"
                                color: shell.accentColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 1; root._activateRow(1, 1) }
                        }
                    }

                    // Row 2: Record Custom Guide Chord
                    Rectangle {
                        readonly property bool focused: root.focusRow === 2
                        width: parent.width
                        height: 46
                        radius: 10
                        color: shell.recordingGuideChord ? "#e6fbbf24" : (focused ? "#226ee7ff" : shell.baseColor)
                        border.width: focused ? 2 : 1
                        border.color: focused ? "#ffffff" : shell.accentColor

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14

                            Text {
                                width: parent.width
                                anchors.verticalCenter: parent.verticalCenter
                                text: shell.recordingGuideChord
                                      ? (shell.recordingChordPreview.length > 0
                                         ? ("Release buttons to save Guide Chord: " + shell.recordingChordPreview)
                                         : "Press & hold desired button(s) on your controller now\u2026")
                                      : "Record Custom Guide Chord from Controller (Press A)"
                                color: shell.recordingGuideChord ? "#090c12" : shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 2; root._activateRow(2, 0) }
                        }
                    }

                    // Row 3: Fallback Chord Toggle + Emulator Warning
                    Rectangle {
                        readonly property bool focused: root.focusRow === 3
                        width: parent.width
                        height: fbWarnCol.implicitHeight + 18
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor

                        Column {
                            id: fbWarnCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 4

                            Row {
                                width: parent.width
                                Text {
                                    width: parent.width * 0.65
                                    text: "Quick Guide Fallback Chord (" + shell.fallbackChordLabel + ")"
                                    color: shell.fgColor
                                    font.pixelSize: 13
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    width: parent.width * 0.35
                                    horizontalAlignment: Text.AlignRight
                                    text: shell.fallbackEnabled ? "ENABLED" : "DISABLED"
                                    color: shell.fallbackEnabled ? "#4ade80" : "#f87171"
                                    font.pixelSize: 12
                                    font.weight: Font.Bold
                                }
                            }

                            Text {
                                width: parent.width
                                text: "Warning: RetroArch & many emulators bind Select+Start to quit games. Change or disable this chord below if you use emulators."
                                color: "#fbbf24"
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 3; root._activateRow(3, 1) }
                        }
                    }

                    // Row 4: Fallback Chord Combo Preset
                    Rectangle {
                        readonly property bool focused: root.focusRow === 4
                        width: parent.width
                        height: 44
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor
                        opacity: shell.fallbackEnabled ? 1.0 : 0.55

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14

                            Text {
                                width: parent.width * 0.50
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Fallback Chord Combo"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                            Text {
                                width: parent.width * 0.50
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: "<  " + shell.fallbackChordLabel + "  >"
                                color: shell.accentColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 4; root._activateRow(4, 1) }
                        }
                    }

                    // Row 5: Hold-Select Quit Duration
                    Rectangle {
                        readonly property bool focused: root.focusRow === 5
                        width: parent.width
                        height: 44
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14

                            Text {
                                width: parent.width * 0.56
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Hold-Select Quit Duration (v0.5.8 default: 2.5s)"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                            Text {
                                width: parent.width * 0.44
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: "<  " + shell.quitHoldSeconds.toFixed(1) + "s  >"
                                color: shell.accentColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 5; root._activateRow(5, 0) }
                        }
                    }

                    // Row 6: Pause Game Tree when Quick Guide Opens
                    Rectangle {
                        readonly property bool focused: root.focusRow === 6
                        width: parent.width
                        height: 44
                        radius: 10
                        color: focused ? "#226ee7ff" : shell.baseColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? shell.accentColor : shell.glassBorderColor

                        Row {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14

                            Text {
                                width: parent.width * 0.68
                                anchors.verticalCenter: parent.verticalCenter
                                text: "Pause Game Process Tree (Wine/Proton/Native) on Quick Guide"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                            Text {
                                width: parent.width * 0.32
                                anchors.verticalCenter: parent.verticalCenter
                                horizontalAlignment: Text.AlignRight
                                text: shell.pauseGameOnOverlay ? "ON (Auto-Resumes)" : "OFF (Grab Only)"
                                color: shell.pauseGameOnOverlay ? "#4ade80" : "#fbbf24"
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { root.focusRow = 6; root._activateRow(6, 1) }
                        }
                    }

                    Text {
                        text: "BUTTON REMAPPING (Press A on any row to rebind · Press X to clear single button)"
                        color: shell.accentColor
                        font.pixelSize: 11
                        font.weight: Font.Bold
                        font.letterSpacing: 0.8
                        topPadding: 8
                    }

                    // Rows 7..7+remapCount-1: Per-Button Remapping
                    Repeater {
                        model: shell.buttonRemapRows
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            readonly property int rowIdx: 7 + index
                            readonly property bool focused: root.focusRow === rowIdx
                            width: bodyCol.width
                            height: 38
                            radius: 8
                            color: modelData.recording ? "#e6fbbf24" : (focused ? "#226ee7ff" : shell.baseColor)
                            border.width: focused ? 2 : 1
                            border.color: focused ? "#ffffff" : shell.glassBorderColor

                            Row {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12

                                Text {
                                    width: parent.width * 0.56
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.label
                                    color: modelData.recording ? "#090c12" : shell.fgColor
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }

                                Text {
                                    width: parent.width * 0.44
                                    anchors.verticalCenter: parent.verticalCenter
                                    horizontalAlignment: Text.AlignRight
                                    text: modelData.recording
                                          ? "Press any controller button now…"
                                          : (modelData.hasCustom ? ("Custom: " + modelData.customSource) : "Default")
                                    color: modelData.recording
                                           ? "#090c12"
                                           : (modelData.hasCustom ? shell.accentColor : shell.fg2Color)
                                    font.pixelSize: 12
                                    font.weight: (modelData.recording || modelData.hasCustom) ? Font.Bold : Font.Normal
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusRow = rowIdx
                                    root._activateRow(rowIdx, 0)
                                }
                            }
                        }
                    }

                    // Reset All Remaps Row
                    Rectangle {
                        readonly property bool focused: root.focusRow === root.resetRow
                        width: parent.width
                        height: 42
                        radius: 10
                        color: focused ? "#33ef4444" : shell.glassColor
                        border.width: focused ? 2 : 1
                        border.color: focused ? "#ffffff" : "#66ef4444"

                        Text {
                            anchors.centerIn: parent
                            text: "Reset All Button Remaps & Layout to Default"
                            color: "#fecaca"
                            font.pixelSize: 12
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.focusRow = root.resetRow
                                shell.resetAllButtonRemaps()
                            }
                        }
                    }
                }
            }

            Text {
                width: parent.width
                text: "Up/Down: Select Setting  \u00b7  Left/Right or A: Change / Rebind  \u00b7  X: Clear Selected Remap  \u00b7  B: Close"
                color: shell.fg2Color
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }
    }
}

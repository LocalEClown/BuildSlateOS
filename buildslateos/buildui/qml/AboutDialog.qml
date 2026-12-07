import QtQuick

Item {
    id: root
    property bool open: false
    property bool suspended: false
    property int activeTab: 0       // 0 = General, Codecs & Log, 1 = Controller Diagnostics
    property int tab0FocusIdx: 0    // 0..3 themes, 4 rescan, 5 check updates, 6 desktop session, 7 steam silent toggle, 8 steam guard, 9 hide steam, 10 refresh log, 11 close
    signal closeRequested()
    signal requestControllerSettings()

    visible: open
    anchors.fill: parent
    z: 85
    focus: visible && !suspended

    onOpenChanged: {
        if (open) {
            shell.refreshDiagnostics()
            shell.refreshDesktopSessionStatus()
            mainFlick.contentY = 0
        }
    }

    onActiveTabChanged: {
        mainFlick.contentY = 0
    }

    function _scrollBy(deltaY) {
        var maxY = Math.max(0, mainFlick.contentHeight - mainFlick.height)
        mainFlick.contentY = Math.max(0, Math.min(maxY, mainFlick.contentY + deltaY))
    }

    function _activateTab0(idx) {
        var themes = ["dark", "midnight", "black", "light"]
        if (idx >= 0 && idx < themes.length) {
            shell.setTheme(themes[idx])
        } else if (idx === 4) {
            shell.rescanLibrary()
        } else if (idx === 5) {
            shell.checkForUpdates()
        } else if (idx === 6) {
            shell.openDesktopSessionModal()
        } else if (idx === 7) {
            shell.setStartSteamSilentOnLaunch(!shell.startSteamSilentOnLaunch)
        } else if (idx === 8) {
            shell.openSteamSilentConfigGuard()
        } else if (idx === 9) {
            shell.minimizeSteamWindowsNow()
        } else if (idx === 10) {
            shell.refreshDiagnostics()
        } else if (idx === 11) {
            root.closeRequested()
        }
    }

    function _handleNav(action) {
        if (action === "lb" || action === "rb") {
            root.activeTab = (root.activeTab === 0 ? 1 : 0)
            return
        }
        if (action === "b") {
            if (root.activeTab === 1 && shell.recordingGuideChord) {
                shell.cancelGuideChordRecording()
                return
            }
            root.closeRequested()
            return
        }
        if (root.activeTab === 1) {
            diagPanel.handlePadAction(action)
            return
        }
        if (action === "left") {
            root.tab0FocusIdx = (root.tab0FocusIdx + 11) % 12
        } else if (action === "right") {
            root.tab0FocusIdx = (root.tab0FocusIdx + 1) % 12
        } else if (action === "up") {
            root._scrollBy(-120)
        } else if (action === "down") {
            root._scrollBy(120)
        } else if (action === "a") {
            root._activateTab0(root.tab0FocusIdx)
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.open || root.suspended)
                return
            root._handleNav(action)
        }
    }

    Keys.onEscapePressed: root._handleNav("b")
    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Q || event.key === Qt.Key_BracketLeft) {
            root.activeTab = 0
            event.accepted = true
        } else if (event.key === Qt.Key_E || event.key === Qt.Key_BracketRight) {
            root.activeTab = 1
            event.accepted = true
        } else if (event.key === Qt.Key_C) {
            root.activeTab = 1
            event.accepted = true
        } else if (event.key === Qt.Key_Left) {
            root._handleNav("left")
            event.accepted = true
        } else if (event.key === Qt.Key_Right) {
            root._handleNav("right")
            event.accepted = true
        } else if (event.key === Qt.Key_Up) {
            root._handleNav("up")
            event.accepted = true
        } else if (event.key === Qt.Key_Down) {
            root._handleNav("down")
            event.accepted = true
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root._handleNav("a")
            event.accepted = true
        } else if (event.key === Qt.Key_Backspace) {
            root._handleNav("b")
            event.accepted = true
        }
    }

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.03, 0.04, 0.07, 0.82)
        MouseArea {
            anchors.fill: parent
            onClicked: root.closeRequested()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 72, 840)
        height: Math.min(parent.height - 56, 740)
        radius: 20
        color: shell.surfaceColor
        border.width: 1
        border.color: shell.glassBorderColor

        MouseArea { anchors.fill: parent }

        Column {
            anchors.fill: parent
            anchors.margins: 26
            spacing: 14

            // Header
            Row {
                width: parent.width
                spacing: 12

                Column {
                    width: parent.width - 128
                    spacing: 3
                    Text {
                        text: shell.productName + "  \u00b7  Settings & Diagnostics"
                        color: shell.fgColor
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                    Text {
                        text: shell.versionLabel + "  \u00b7  Engine: " + shell.engineName + "  \u00b7  " + (shell.sessionMode ? "Native Linux DE Session" : (shell.windowedMode ? "Windowed Mode" : "Fullscreen Mode"))
                        color: shell.accentColor
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }
                }

                Rectangle {
                    readonly property bool isCloseFocused: root.activeTab === 0 && root.tab0FocusIdx === 11
                    width: 116
                    height: 36
                    radius: 10
                    color: shell.accentColor
                    border.width: isCloseFocused ? 2 : 0
                    border.color: "#ffffff"
                    anchors.verticalCenter: parent.verticalCenter

                    Text {
                        anchors.centerIn: parent
                        text: "Close (B / Esc)"
                        color: "#090c12"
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

            // Tab Strip (LB / RB / Q / E)
            Row {
                width: parent.width
                spacing: 10

                Repeater {
                    model: [
                        { idx: 0, label: "General, Codecs & Log" },
                        { idx: 1, label: "Controller Diagnostics" + (shell.controllerConnected ? (" (" + shell.controllerCount + ")") : "") }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool selected: root.activeTab === modelData.idx
                        height: 34
                        width: tabTxt.implicitWidth + 28
                        radius: 17
                        color: selected ? shell.accentColor : shell.glassColor
                        border.width: selected ? 0 : 1
                        border.color: shell.glassBorderColor

                        Text {
                            id: tabTxt
                            anchors.centerIn: parent
                            text: modelData.label
                            color: selected ? "#090c12" : shell.fgColor
                            font.pixelSize: 12
                            font.weight: selected ? Font.Bold : Font.DemiBold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.activeTab = modelData.idx
                        }
                    }
                }

                Text {
                    text: "Switch Tabs: LB / RB or Q / E"
                    color: shell.fg2Color
                    font.pixelSize: 11
                    anchors.verticalCenter: parent.verticalCenter
                }
            }

            Rectangle { width: parent.width; height: 1; color: shell.glassBorderColor }

            // Scrollable Tab Body
            Flickable {
                id: mainFlick
                width: parent.width
                height: parent.height - 116
                contentWidth: width
                contentHeight: root.activeTab === 0 ? tab0Col.implicitHeight : diagPanel.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds

                // TAB 0: General, Codecs & Log
                Column {
                    id: tab0Col
                    visible: root.activeTab === 0
                    width: parent.width
                    spacing: 14

                    // Quick Appearance & Library Actions
                    Flow {
                        width: parent.width
                        spacing: 10

                        Text {
                            text: "Theme:"
                            color: shell.fg2Color
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            height: 32
                            verticalAlignment: Text.AlignVCenter
                        }

                        Repeater {
                            model: [
                                { id: "dark", name: "Dark" },
                                { id: "midnight", name: "Midnight" },
                                { id: "black", name: "OLED Black" },
                                { id: "light", name: "Light" }
                            ]

                            delegate: Rectangle {
                                required property var modelData
                                required property int index
                                readonly property bool active: shell.themeId === modelData.id
                                readonly property bool isPadFocused: root.tab0FocusIdx === index
                                height: 32
                                width: thTxt.implicitWidth + 22
                                radius: 16
                                color: active ? shell.accentColor : shell.glassColor
                                border.width: isPadFocused ? 2 : (active ? 0 : 1)
                                border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                                Text {
                                    id: thTxt
                                    anchors.centerIn: parent
                                    text: modelData.name
                                    color: active ? "#090c12" : shell.fgColor
                                    font.pixelSize: 12
                                    font.weight: active ? Font.Bold : Font.Medium
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        root.tab0FocusIdx = index
                                        shell.setTheme(modelData.id)
                                    }
                                }
                            }
                        }

                        Rectangle {
                            readonly property bool isPadFocused: root.tab0FocusIdx === 4
                            height: 32
                            width: rescanTxt.implicitWidth + 24
                            radius: 16
                            color: shell.glassColor
                            border.width: isPadFocused ? 2 : 1
                            border.color: isPadFocused ? "#ffffff" : shell.accentColor

                            Text {
                                id: rescanTxt
                                anchors.centerIn: parent
                                text: shell.scanning ? "Scanning\u2026" : "Rescan Library (R)"
                                color: shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.tab0FocusIdx = 4
                                    shell.rescanLibrary()
                                }
                            }
                        }
                    }

                    // BuildSlateOS GitHub Software Updates
                    Rectangle {
                        width: parent.width
                        height: updCol.implicitHeight + 24
                        radius: 12
                        color: shell.baseColor
                        border.width: 1
                        border.color: shell.updateAvailable ? shell.accentColor : shell.glassBorderColor

                        Column {
                            id: updCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 12
                            spacing: 8

                            Row {
                                width: parent.width
                                spacing: 12

                                Column {
                                    width: parent.width - checkUpdBtn.width - 12
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter

                                    Text {
                                        text: "Software Updates  (GitHub: LocalEClown/BuildSlateOS)"
                                        color: shell.accentColor
                                        font.pixelSize: 13
                                        font.weight: Font.Bold
                                    }

                                    Text {
                                        width: parent.width
                                        text: shell.updateStatusText
                                        color: shell.fgColor
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                    }
                                }

                                Rectangle {
                                    id: checkUpdBtn
                                    readonly property bool isPadFocused: root.tab0FocusIdx === 5
                                    height: 36
                                    width: checkUpdTxt.implicitWidth + 26
                                    radius: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                    color: isPadFocused ? shell.accentColor : (shell.updateAvailable ? "#2e6ee7ff" : shell.glassColor)
                                    border.width: isPadFocused ? 2 : 1
                                    border.color: isPadFocused ? "#ffffff" : shell.accentColor

                                    Text {
                                        id: checkUpdTxt
                                        anchors.centerIn: parent
                                        text: shell.updateChecking ? "Checking\u2026" : "Check for Updates"
                                        color: isPadFocused ? "#090c12" : shell.fgColor
                                        font.pixelSize: 12
                                        font.weight: Font.Bold
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.tab0FocusIdx = 5
                                            shell.checkForUpdates()
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Native Linux Desktop Environment (Wayland Session)
                    Rectangle {
                        width: parent.width
                        height: deCardCol.implicitHeight + 24
                        radius: 12
                        color: shell.baseColor
                        border.width: 1
                        border.color: shell.sessionMode ? "#4ade80" : (shell.deSessionInstalled ? shell.accentColor : shell.glassBorderColor)

                        Column {
                            id: deCardCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 12
                            spacing: 8

                            Row {
                                width: parent.width
                                spacing: 12

                                Column {
                                    width: parent.width - deSetupBtn.width - 12
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter

                                    Text {
                                        text: "Native Linux Desktop Environment (Wayland Session)"
                                        color: shell.sessionMode ? "#4ade80" : shell.accentColor
                                        font.pixelSize: 13
                                        font.weight: Font.Bold
                                    }

                                    Text {
                                        width: parent.width
                                        text: shell.deSessionSummary
                                        color: shell.fgColor
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                    }
                                }

                                Rectangle {
                                    id: deSetupBtn
                                    readonly property bool isPadFocused: root.tab0FocusIdx === 6
                                    height: 36
                                    width: deSetupTxt.implicitWidth + 26
                                    radius: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                    color: isPadFocused ? shell.accentColor : shell.glassColor
                                    border.width: isPadFocused ? 2 : 1
                                    border.color: isPadFocused ? "#ffffff" : shell.accentColor

                                    Text {
                                        id: deSetupTxt
                                        anchors.centerIn: parent
                                        text: shell.deSessionInstalled ? "Manage DE Session\u2026" : "Install DE Session\u2026"
                                        color: isPadFocused ? "#090c12" : shell.fgColor
                                        font.pixelSize: 12
                                        font.weight: Font.Bold
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.tab0FocusIdx = 6
                                            shell.openDesktopSessionModal()
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Steam Silent Startup & Big Picture Guard (Phase 2.2)
                    Rectangle {
                        width: parent.width
                        height: steamCol.implicitHeight + 24
                        radius: 12
                        color: shell.baseColor
                        border.width: 1
                        border.color: shell.steamSilentConfigNeedsPatch ? "#88fbbf24" : shell.glassBorderColor

                        Column {
                            id: steamCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 12
                            spacing: 8

                            Text {
                                text: "Steam Silent Background Launch & Big Picture Guard"
                                color: shell.accentColor
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }

                            Text {
                                width: parent.width
                                text: shell.steamSilentConfigSummary
                                color: shell.fgColor
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }

                            Flow {
                                width: parent.width
                                spacing: 8

                                Rectangle {
                                    readonly property bool isPadFocused: root.tab0FocusIdx === 7
                                    height: 30
                                    width: stSilentTxt.implicitWidth + 22
                                    radius: 10
                                    color: shell.startSteamSilentOnLaunch ? "#264ade80" : shell.glassColor
                                    border.width: isPadFocused ? 2 : 1
                                    border.color: isPadFocused ? "#ffffff" : (shell.startSteamSilentOnLaunch ? "#4ade80" : shell.glassBorderColor)

                                    Text {
                                        id: stSilentTxt
                                        anchors.centerIn: parent
                                        text: "Start Steam silently on launch: " + (shell.startSteamSilentOnLaunch ? "ON" : "OFF")
                                        color: shell.fgColor
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.tab0FocusIdx = 7
                                            shell.setStartSteamSilentOnLaunch(!shell.startSteamSilentOnLaunch)
                                        }
                                    }
                                }

                                Rectangle {
                                    readonly property bool isPadFocused: root.tab0FocusIdx === 8
                                    height: 30
                                    width: stGuardTxt.implicitWidth + 22
                                    radius: 10
                                    color: shell.steamSilentConfigNeedsPatch ? "#33fbbf24" : shell.glassColor
                                    border.width: isPadFocused ? 2 : 1
                                    border.color: isPadFocused ? "#ffffff" : (shell.steamSilentConfigNeedsPatch ? "#fbbf24" : shell.accentColor)

                                    Text {
                                        id: stGuardTxt
                                        anchors.centerIn: parent
                                        text: "Steam Silent Config Guard…"
                                        color: shell.fgColor
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.tab0FocusIdx = 8
                                            shell.openSteamSilentConfigGuard()
                                        }
                                    }
                                }

                                Rectangle {
                                    readonly property bool isPadFocused: root.tab0FocusIdx === 9
                                    height: 30
                                    width: stMinTxt.implicitWidth + 22
                                    radius: 10
                                    color: shell.glassColor
                                    border.width: isPadFocused ? 2 : 1
                                    border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                                    Text {
                                        id: stMinTxt
                                        anchors.centerIn: parent
                                        text: "Hide Steam Windows Now"
                                        color: shell.fgColor
                                        font.pixelSize: 11
                                        font.weight: Font.Medium
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.tab0FocusIdx = 9
                                            shell.minimizeSteamWindowsNow()
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Video Codec Diagnostics Box
                    Rectangle {
                        width: parent.width
                        height: codecCol.implicitHeight + 24
                        radius: 12
                        color: shell.baseColor
                        border.width: 1
                        border.color: shell.glassBorderColor

                        Column {
                            id: codecCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 12
                            spacing: 8

                            Text {
                                text: "Hero Video Codecs (QtMultimedia & Fedora)"
                                color: shell.accentColor
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }

                            Text {
                                width: parent.width
                                text: shell.codecDiagnosticsText
                                color: shell.fgColor
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }

                            Text {
                                width: parent.width
                                text: "Graphical Fedora KDE steps for MP4 (H.264 / HEVC) hero videos:\n"
                                      + "1. WebM/VP9 videos play natively out of the box (drop a .webm file beside your .mp4 for automatic fallback).\n"
                                      + "2. For H.264/HEVC MP4s: open rpmfusion.org/Configuration in your browser, click 'RPM Fusion free for Fedora', and double-click the downloaded .rpm to install it in Discover.\n"
                                      + "3. Open Discover -> Refresh/Updates -> search for 'FFmpeg' or 'libavcodec-freeworld' -> Install -> relaunch BuildSlateOS."
                                color: shell.fg2Color
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }
                        }
                    }

                    // System & Paths Summary
                    Column {
                        width: parent.width
                        spacing: 4

                        Text {
                            width: parent.width
                            text: "Runtime:  " + shell.qtInfo + "  \u00b7  " + shell.platformInfo
                            color: shell.fgColor
                            font.pixelSize: 11
                            wrapMode: Text.WordWrap
                        }
                        Text {
                            width: parent.width
                            text: "BuildUI Config:  " + shell.configDirPath + "   |   Log:  " + shell.logFilePath
                            color: shell.fg2Color
                            font.pixelSize: 11
                            wrapMode: Text.WrapAnywhere
                        }
                        Text {
                            width: parent.width
                            text: "Scanned Sources:  " + shell.sourceSummaryText
                            color: shell.fg2Color
                            font.pixelSize: 11
                            wrapMode: Text.WordWrap
                        }
                    }

                    // Last Overlay Error Box inside In-App Log Viewer (Phase 2.2)
                    Rectangle {
                        visible: shell.hasOverlayError
                        width: parent.width
                        height: logOvErrCol.implicitHeight + 20
                        radius: 10
                        color: "#2a200a0a"
                        border.width: 2
                        border.color: "#f87171"

                        Column {
                            id: logOvErrCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            spacing: 6

                            Row {
                                width: parent.width
                                spacing: 10

                                Text {
                                    width: parent.width - 96
                                    text: "Last Overlay Error  (Exit Code: " + shell.lastOverlayExitCode + ")"
                                    color: "#fca5a5"
                                    font.pixelSize: 12
                                    font.weight: Font.Bold
                                    anchors.verticalCenter: parent.verticalCenter
                                }

                                Rectangle {
                                    width: 84
                                    height: 22
                                    radius: 6
                                    color: "#33f87171"
                                    border.width: 1
                                    border.color: "#f87171"

                                    Text {
                                        anchors.centerIn: parent
                                        text: "Clear"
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

                            Text {
                                width: parent.width
                                text: shell.lastOverlayError
                                color: "#fecaca"
                                font.family: "monospace"
                                font.pixelSize: 10
                                wrapMode: Text.WrapAnywhere
                            }
                        }
                    }

                    // Live Tail of ~/.cache/buildui/phase1.log
                    Column {
                        width: parent.width
                        spacing: 6

                        Row {
                            width: parent.width
                            spacing: 12

                            Text {
                                text: "Diagnostics Log (phase1.log)"
                                color: shell.fgColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Rectangle {
                                readonly property bool isPadFocused: root.tab0FocusIdx === 10
                                height: 26
                                width: refTxt.implicitWidth + 18
                                radius: 8
                                color: shell.glassColor
                                border.width: isPadFocused ? 2 : 1
                                border.color: isPadFocused ? "#ffffff" : shell.glassBorderColor

                                Text {
                                    id: refTxt
                                    anchors.centerIn: parent
                                    text: "Refresh Log"
                                    color: shell.fgColor
                                    font.pixelSize: 11
                                    font.weight: Font.Medium
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        root.tab0FocusIdx = 10
                                        shell.refreshDiagnostics()
                                    }
                                }
                            }
                        }

                        Rectangle {
                            width: parent.width
                            height: 170
                            radius: 10
                            color: shell.baseColor
                            border.width: 1
                            border.color: shell.glassBorderColor
                            clip: true

                            Flickable {
                                anchors.fill: parent
                                anchors.margins: 10
                                contentWidth: width
                                contentHeight: logTxt.implicitHeight
                                clip: true

                                Text {
                                    id: logTxt
                                    width: parent.width
                                    text: shell.recentLogText
                                    color: shell.fg2Color
                                    font.family: "monospace"
                                    font.pixelSize: 10
                                    wrapMode: Text.WrapAnywhere
                                }
                            }
                        }
                    }

                    Text {
                        width: parent.width
                        text: "Pad: Left/Right Select · A Activate · LB/RB Controller Diagnostics · B Close  |  Keys: C Diagnostics · Q/E Tabs · S Settings · R Rescan"
                        color: shell.fg2Color
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                    }
                }

                // TAB 1: Live Evdev Controller Diagnostics & Guide Chord Remapping
                ControllerDiagnosticsPanel {
                    id: diagPanel
                    visible: root.activeTab === 1
                    open: root.open && !root.suspended && root.activeTab === 1
                    width: parent.width
                    onScrollRequested: function(deltaY) {
                        root._scrollBy(deltaY)
                    }
                    onRequestControllerSettings: root.requestControllerSettings()
                }
            }
        }
    }
}

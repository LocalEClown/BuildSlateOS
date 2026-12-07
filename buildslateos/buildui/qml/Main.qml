import QtQuick
import QtQuick.Window

Window {
    id: win
    visible: true
    width: 1440
    height: 860
    minimumWidth: 1024
    minimumHeight: 640
    visibility: shell.windowedMode ? Window.Windowed : Window.FullScreen
    title: shell.productName
    color: shell.baseColor

    property string focusZone: "carousel" // "top" | "carousel" | "dock"
    property int topFocusIndex: 0
    property int dockFocusIndex: 0
    property bool topHover: false
    property bool filterPeek: false
    property bool detailOpen: false
    property bool settingsOpen: false
    property bool controllerSettingsOpen: false
    property bool homeQuickGuideOpen: false
    property bool powerOpen: false
    property int powerFocusIdx: 0
    property int forceFocusIdx: 0

    readonly property bool forceCloseOpen: shell.forceClosePromptVisible
    readonly property bool modalOpen: shell.migrationPromptVisible || shell.steamSilentGuardOpen || shell.updateModalOpen || detailOpen || settingsOpen || controllerSettingsOpen || homeQuickGuideOpen || powerOpen || forceCloseOpen
    readonly property bool menuActive: focusZone === "top" || focusZone === "dock"
    readonly property bool topBarRevealed: (focusZone === "top" || topHover || filterPeek) && !modalOpen

    onActiveChanged: {
        if (!active) {
            shell.clearHeldInputs("window_focus_lost")
        }
    }

    onModalOpenChanged: {
        shell.clearHeldInputs("modal_transition")
        shell.setCarouselContext(focusZone === "carousel" && !modalOpen, shell.movingCardId.length > 0)
    }

    onFocusZoneChanged: {
        shell.setCarouselContext(focusZone === "carousel" && !modalOpen, shell.movingCardId.length > 0)
    }

    function openSettings(tabIdx) {
        aboutDialog.activeTab = tabIdx
        win.settingsOpen = true
    }

    function _handleHomePadAction(action) {
        if (win.forceCloseOpen) {
            if (action === "left") {
                win.forceFocusIdx = 0
            } else if (action === "right") {
                win.forceFocusIdx = 1
            } else if (action === "b") {
                shell.cancelForceCloseGame()
            } else if (action === "a") {
                if (win.forceFocusIdx === 1) {
                    shell.confirmForceCloseGame()
                } else {
                    shell.cancelForceCloseGame()
                }
            }
            return
        }

        if (win.powerOpen) {
            if (action === "left") {
                win.powerFocusIdx = 0
            } else if (action === "right") {
                win.powerFocusIdx = 1
            } else if (action === "b") {
                win.powerOpen = false
            } else if (action === "a") {
                if (win.powerFocusIdx === 0) {
                    shell.quitApp()
                } else {
                    win.powerOpen = false
                }
            }
            return
        }

        if (win.modalOpen)
            return

        // While actively moving a card via Hold-Y: Left/Right reorders, A/Y places, B cancels
        if (shell.movingCardId.length > 0) {
            if (action === "left") {
                shell.shiftGrabbedCard(-1)
            } else if (action === "right") {
                shell.shiftGrabbedCard(1)
            } else if (action === "a" || action === "y") {
                shell.endGrabCard(true)
            } else if (action === "b") {
                shell.endGrabCard(false)
            }
            return
        }

        if (action === "lb") {
            shell.cycleFilter(-1)
            win._triggerFilterPeek()
            return
        }
        if (action === "rb") {
            shell.cycleFilter(1)
            win._triggerFilterPeek()
            return
        }
        if (action === "lt") {
            if (shell.libraryModel.count > 0) {
                win.focusZone = "carousel"
                shell.setFocusedIndex(0)
            }
            return
        }
        if (action === "rt") {
            if (shell.libraryModel.count > 0) {
                win.focusZone = "carousel"
                shell.setFocusedIndex(shell.libraryModel.count - 1)
            }
            return
        }
        if (action === "r3") {
            if (win.focusZone === "carousel") {
                shell.cycleActiveTabSort()
            }
            return
        }
        if (action === "b") {
            if (win.focusZone !== "carousel") {
                win.focusZone = "carousel"
            }
            return
        }
        if (action === "up") {
            if (win.focusZone === "dock") {
                win.focusZone = "carousel"
            } else if (win.focusZone === "carousel") {
                win.focusZone = "top"
                var curTabIdx = shell.filterTabs.indexOf(shell.activeFilter)
                win.topFocusIndex = curTabIdx >= 0 ? curTabIdx : 0
            }
            return
        }
        if (action === "down") {
            if (win.focusZone === "top") {
                win.focusZone = "carousel"
            } else if (win.focusZone === "carousel") {
                win.focusZone = "dock"
            }
            return
        }
        if (action === "left") {
            if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                shell.setFocusedIndex(shell.focusedIndex - 1)
            } else if (win.focusZone === "top") {
                win.topFocusIndex = Math.max(0, win.topFocusIndex - 1)
            } else if (win.focusZone === "dock") {
                win.dockFocusIndex = Math.max(0, win.dockFocusIndex - 1)
            }
            return
        }
        if (action === "right") {
            if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                shell.setFocusedIndex(shell.focusedIndex + 1)
            } else if (win.focusZone === "top") {
                win.topFocusIndex = Math.min(topBar.totalItems - 1, win.topFocusIndex + 1)
            } else if (win.focusZone === "dock") {
                win.dockFocusIndex = Math.min(shell.dockEntries.length - 1, win.dockFocusIndex + 1)
            }
            return
        }
        if (action === "a") {
            if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                win.detailOpen = true
            } else if (win.focusZone === "top") {
                topBar.activateIndex(win.topFocusIndex)
            } else if (win.focusZone === "dock") {
                dockBar.activateIndex(win.dockFocusIndex)
            }
            return
        }
        if (action === "x") {
            if ((win.focusZone === "carousel" || win.focusZone === "dock") && shell.libraryModel.count > 0) {
                shell.toggleDockPinCurrent()
            }
            return
        }
        if (action === "start") {
            win.openSettings(0)
            return
        }
    }

    Connections {
        target: shell
        function onFocusChanged() {
            if (carouselView.currentIndex !== shell.focusedIndex && shell.libraryModel.count > 0) {
                carouselView.currentIndex = shell.focusedIndex
            }
        }
        function onToastChanged() {
            if (shell.toastText.length > 0) {
                toastTimer.restart()
            }
        }
        function onRequestOpenDiagnosticsModal() {
            win.detailOpen = false
            win.powerOpen = false
            win.homeQuickGuideOpen = false
            win.controllerSettingsOpen = false
            win.openSettings(1)
        }
        function onRequestOpenControllerSettings() {
            win.detailOpen = false
            win.powerOpen = false
            win.homeQuickGuideOpen = false
            win.controllerSettingsOpen = true
        }
        function onRequestOpenHomeQuickGuide() {
            if (win.homeQuickGuideOpen) {
                win.homeQuickGuideOpen = false
                return
            }
            if (win.detailOpen || win.settingsOpen || win.controllerSettingsOpen || win.powerOpen || shell.steamSilentGuardOpen || shell.updateModalOpen)
                return
            win.homeQuickGuideOpen = true
        }
        function onGameStateChanged() {
            if (shell.forceClosePromptVisible) {
                win.forceFocusIdx = 0
            }
        }
        function onPadAction(action) {
            win._handleHomePadAction(action)
        }
    }

    Timer {
        id: toastTimer
        interval: 3200
        repeat: false
        onTriggered: shell.clearToast()
    }

    Timer {
        id: filterPeekTimer
        interval: 1800
        repeat: false
        onTriggered: win.filterPeek = false
    }

    function _triggerFilterPeek() {
        win.filterPeek = true
        filterPeekTimer.restart()
    }

    // Full-bleed Hero Backdrop + Animated WebP/GIF + QtMultimedia video layer
    HeroBackdrop {
        anchors.fill: parent
        paused: win.modalOpen
    }

    // Main keyboard & exact v0.5.8 layout root
    Item {
        id: mainRoot
        anchors.fill: parent
        focus: !win.modalOpen

        Keys.onPressed: function(event) {
            if (win.modalOpen)
                return

            if (event.key === Qt.Key_Q) {
                shell.cycleFilter(-1)
                win._triggerFilterPeek()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_E) {
                shell.cycleFilter(1)
                win._triggerFilterPeek()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_F) {
                shell.toggleFavoriteCurrent()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_R) {
                shell.rescanLibrary()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_T) {
                shell.cycleTheme()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_S) {
                win.openSettings(0)
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_C) {
                win.openSettings(1)
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_X && win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                shell.toggleDockPinCurrent()
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_Y && win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                if (shell.movingCardId.length > 0) {
                    shell.endGrabCard(true)
                } else {
                    shell.startGrabCard()
                }
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_G) {
                win.homeQuickGuideOpen = true
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_Home && shell.libraryModel.count > 0) {
                win.focusZone = "carousel"
                shell.setFocusedIndex(0)
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_End && shell.libraryModel.count > 0) {
                win.focusZone = "carousel"
                shell.setFocusedIndex(shell.libraryModel.count - 1)
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_Escape) {
                if (shell.movingCardId.length > 0) {
                    shell.endGrabCard(false)
                    event.accepted = true
                    return
                }
                if (win.focusZone !== "carousel") {
                    win.focusZone = "carousel"
                    event.accepted = true
                    return
                }
            }

            if (event.key === Qt.Key_Up) {
                if (win.focusZone === "dock") {
                    win.focusZone = "carousel"
                } else if (win.focusZone === "carousel") {
                    win.focusZone = "top"
                    var curTabIdx = shell.filterTabs.indexOf(shell.activeFilter)
                    win.topFocusIndex = curTabIdx >= 0 ? curTabIdx : 0
                }
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_Down) {
                if (win.focusZone === "top") {
                    win.focusZone = "carousel"
                } else if (win.focusZone === "carousel") {
                    win.focusZone = "dock"
                }
                event.accepted = true
                return
            }

            if (event.key === Qt.Key_Left) {
                if (shell.movingCardId.length > 0) {
                    shell.shiftGrabbedCard(-1)
                } else if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                    shell.setFocusedIndex(shell.focusedIndex - 1)
                } else if (win.focusZone === "top") {
                    win.topFocusIndex = Math.max(0, win.topFocusIndex - 1)
                } else if (win.focusZone === "dock") {
                    win.dockFocusIndex = Math.max(0, win.dockFocusIndex - 1)
                }
                event.accepted = true
                return
            }
            if (event.key === Qt.Key_Right) {
                if (shell.movingCardId.length > 0) {
                    shell.shiftGrabbedCard(1)
                } else if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                    shell.setFocusedIndex(shell.focusedIndex + 1)
                } else if (win.focusZone === "top") {
                    win.topFocusIndex = Math.min(topBar.totalItems - 1, win.topFocusIndex + 1)
                } else if (win.focusZone === "dock") {
                    win.dockFocusIndex = Math.min(shell.dockEntries.length - 1, win.dockFocusIndex + 1)
                }
                event.accepted = true
                return
            }

            if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                if (shell.movingCardId.length > 0) {
                    shell.endGrabCard(true)
                } else if (win.focusZone === "carousel" && shell.libraryModel.count > 0) {
                    win.detailOpen = true
                } else if (win.focusZone === "top") {
                    topBar.activateIndex(win.topFocusIndex)
                } else if (win.focusZone === "dock") {
                    dockBar.activateIndex(win.dockFocusIndex)
                }
                event.accepted = true
                return
            }
        }

        // Exact v0.5.8 `#ui` main canvas — scales down to 0.92 when TopBar or Dock has focus
        Item {
            id: uiCanvas
            anchors.fill: parent
            scale: win.menuActive ? 0.92 : 1.0
            opacity: win.menuActive ? 0.45 : 1.0

            Behavior on scale {
                NumberAnimation { duration: 220; easing.type: Easing.OutCubic }
            }
            Behavior on opacity {
                NumberAnimation { duration: 220; easing.type: Easing.OutCubic }
            }

            // Exact v0.5.8 `#info` Hero Logo / Title honoring marginLeft and ui.hud.heroInfo (x, y, anchor, fontSize, visible)
            Column {
                id: heroInfo
                readonly property bool isCenterAnchor: shell.heroHudAnchor.endsWith("center")
                readonly property bool isRightAnchor: shell.heroHudAnchor.endsWith("right")
                visible: shell.heroHudVisible
                x: isCenterAnchor
                   ? Math.round((parent.width - width) / 2) + shell.heroHudX
                   : (isRightAnchor
                      ? (parent.width - width - shell.marginLeft + shell.heroHudX)
                      : (shell.marginLeft + shell.heroHudX))
                y: 104 + shell.heroHudY
                width: Math.min(parent.width * 0.56, 820)
                spacing: 8
                opacity: win.focusZone === "dock" ? 0.0 : 1.0

                Behavior on opacity {
                    NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
                }

                Item {
                    width: parent.width
                    height: heroLogo.status === Image.Ready ? 80 : heroTitleText.implicitHeight

                    Image {
                        id: heroLogo
                        anchors.verticalCenter: parent.verticalCenter
                        x: heroInfo.isCenterAnchor
                           ? Math.round((parent.width - width) / 2)
                           : (heroInfo.isRightAnchor ? (parent.width - width) : 0)
                        height: 80
                        width: Math.min(parent.width, 380)
                        source: shell.focusedLogoUrl
                        fillMode: Image.PreserveAspectFit
                        horizontalAlignment: heroInfo.isCenterAnchor
                                             ? Image.AlignHCenter
                                             : (heroInfo.isRightAnchor ? Image.AlignRight : Image.AlignLeft)
                        asynchronous: true
                        smooth: true
                        visible: status === Image.Ready
                    }

                    Text {
                        id: heroTitleText
                        width: parent.width
                        visible: heroLogo.status !== Image.Ready
                        text: shell.libraryModel.count > 0 ? shell.focusedTitle : shell.productName
                        color: shell.fgColor
                        font.pixelSize: shell.heroFontSize
                        font.weight: Font.Black
                        horizontalAlignment: heroInfo.isCenterAnchor
                                             ? Text.AlignHCenter
                                             : (heroInfo.isRightAnchor ? Text.AlignRight : Text.AlignLeft)
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        style: Text.Outline
                        styleColor: Qt.rgba(0, 0, 0, 0.45)
                    }
                }

                // Hidden by default to match v0.5.8 (`showHeroMeta: false`), shown only if user enabled it
                Text {
                    visible: shell.showHeroMeta && shell.libraryModel.count > 0
                    width: parent.width
                    text: {
                        var parts = []
                        if (shell.focusedSource.length > 0) parts.push(shell.focusedSource)
                        if (shell.focusedPlaytime.length > 0) parts.push(shell.focusedPlaytime)
                        if (shell.focusedFavorite) parts.push("\u2605 Favorite")
                        return parts.join("  \u00b7  ")
                    }
                    color: shell.fg2Color
                    font.pixelSize: 15
                    font.weight: Font.Medium
                    horizontalAlignment: heroInfo.isCenterAnchor
                                         ? Text.AlignHCenter
                                         : (heroInfo.isRightAnchor ? Text.AlignRight : Text.AlignLeft)
                }

                Text {
                    visible: shell.scanning
                    text: shell.scanStatusText
                    color: shell.accentColor
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
            }

            // Exact v0.5.8 Vertically & Horizontally Centered 60 fps Portrait Carousel
            Item {
                id: carouselContainer
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: -6
                height: shell.cardHeight + 72

                ListView {
                    id: carouselView
                    anchors.fill: parent
                    orientation: ListView.Horizontal
                    spacing: shell.cardGap
                    // Center even the first and last cards dead-center horizontally, matching v0.5.8!
                    readonly property real centerOffset: Math.max(shell.marginLeft, (width - shell.cardWidth) / 2)
                    leftMargin: centerOffset
                    rightMargin: centerOffset
                    clip: false
                    cacheBuffer: 960
                    model: shell.libraryModel
                    currentIndex: shell.focusedIndex

                    preferredHighlightBegin: centerOffset
                    preferredHighlightEnd: centerOffset + shell.cardWidth
                    highlightRangeMode: ListView.StrictlyEnforceRange
                    highlightMoveDuration: 190
                    highlightMoveVelocity: -1

                    delegate: Item {
                        id: delegateRoot
                        width: shell.cardWidth
                        height: carouselView.height

                        required property int index
                        required property string itemId
                        required property string title
                        required property string initial
                        required property string source
                        required property string playtimeLabel
                        required property string cardColor
                        required property string gridUrl
                        required property bool favorite

                        GameCard {
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.verticalCenterOffset: -10
                            isFocused: (win.focusZone === "carousel") && (shell.focusedIndex === delegateRoot.index)
                            itemId: delegateRoot.itemId
                            title: delegateRoot.title
                            initial: delegateRoot.initial
                            source: delegateRoot.source
                            playtimeLabel: delegateRoot.playtimeLabel
                            cardColor: delegateRoot.cardColor
                            gridUrl: delegateRoot.gridUrl
                            favorite: delegateRoot.favorite

                            onClicked: {
                                win.focusZone = "carousel"
                                if (shell.focusedIndex === delegateRoot.index) {
                                    win.detailOpen = true
                                } else {
                                    shell.setFocusedIndex(delegateRoot.index)
                                }
                            }

                            onDoubleClicked: {
                                win.focusZone = "carousel"
                                shell.setFocusedIndex(delegateRoot.index)
                                win.detailOpen = true
                            }
                        }
                    }
                }

                // Empty / Loading State
                Column {
                    visible: shell.libraryModel.count === 0
                    anchors.centerIn: parent
                    spacing: 10

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: shell.scanning
                              ? "Scanning Installed Games & Local Media\u2026"
                              : ("No items in " + shell.activeFilter)
                        color: shell.fgColor
                        font.pixelSize: 22
                        font.weight: Font.DemiBold
                    }

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: shell.scanning
                              ? shell.scanStatusText
                              : "Press Q / E to switch filters, or press R to rescan."
                        color: shell.fg2Color
                        font.pixelSize: 13
                    }
                }
            }
        }

        // Exact v0.5.8 `#dim` scrim when TopBar or Dock has focus
        Rectangle {
            anchors.fill: parent
            color: Qt.rgba(0.0, 0.0, 0.0, 0.36)
            opacity: win.menuActive ? 1.0 : 0.0
            visible: opacity > 0.01
            z: 20

            Behavior on opacity {
                NumberAnimation { duration: 200; easing.type: Easing.OutCubic }
            }

            MouseArea {
                anchors.fill: parent
                enabled: win.menuActive
                onClicked: win.focusZone = "carousel"
            }
        }

        // Top-edge hover container + exact v0.5.8 Top Bar (hidden at rest, slides down on Up / top hover / Q-E peek)
        Item {
            id: topHoverZone
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            height: Math.max(96, 88 + shell.topbarHudY)
            z: 40

            HoverHandler {
                id: topEdgeHover
                onHoveredChanged: win.topHover = hovered
            }

            TopBar {
                id: topBar
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                activeZone: win.focusZone === "top"
                revealed: win.topBarRevealed
                focusedActionIndex: win.topFocusIndex
                onRequestSettings: win.openSettings(0)
                onRequestPower: {
                    win.powerFocusIdx = 0
                    win.powerOpen = true
                }
            }
        }

        // Exact v0.5.8 Floating Bottom Dock (`bottom: 30` + ui.hud.dock offsets)
        DockBar {
            id: dockBar
            visible: shell.dockHudVisible
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 30
            z: 40
            activeZone: win.focusZone === "dock"
            focusedIndex: win.dockFocusIndex
            onRequestSettings: win.openSettings(0)

            transform: Translate {
                x: shell.dockHudX
                y: shell.dockHudY
            }
        }

        // Guaranteed On-Screen Hero Video Codec Fallback Note (ALWAYS visible & clickable when a video fails)
        Rectangle {
            id: fallbackBanner
            visible: shell.showHeroVideoFallbackNote && !win.modalOpen
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.rightMargin: 32
            anchors.topMargin: win.topBarRevealed ? 92 : 28
            width: Math.min(parent.width - 64, 520)
            height: fallbackCol.implicitHeight + 24
            radius: 14
            color: shell.panelColor
            border.width: 2
            border.color: shell.accentColor
            z: 62

            Behavior on anchors.topMargin {
                NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
            }

            Column {
                id: fallbackCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 12
                spacing: 8

                Row {
                    width: parent.width
                    spacing: 10

                    Rectangle {
                        width: 10
                        height: 10
                        radius: 5
                        color: shell.accentColor
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    Text {
                        width: parent.width - 20
                        text: shell.heroVideoFallbackNote
                        color: shell.fgColor
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }
                }

                Text {
                    visible: shell.heroVideoFallbackDetail.length > 0
                    width: parent.width
                    text: "Decoder details: " + shell.heroVideoFallbackDetail
                    color: shell.fg2Color
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }

                Row {
                    spacing: 8

                    Rectangle {
                        width: diagBtnTxt.implicitWidth + 20
                        height: 28
                        radius: 8
                        color: shell.accentColor

                        Text {
                            id: diagBtnTxt
                            anchors.centerIn: parent
                            text: "Codec & Log Info"
                            color: "#090c12"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: win.openSettings(0)
                        }
                    }

                    Rectangle {
                        width: 68
                        height: 28
                        radius: 8
                        color: shell.glassColor
                        border.width: 1
                        border.color: shell.glassBorderColor

                        Text {
                            anchors.centerIn: parent
                            text: "Dismiss"
                            color: shell.fgColor
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: shell.dismissHeroVideoNote()
                        }
                    }
                }
            }
        }

        // Active Running Game Pill (shown ONLY while a game is running)
        Rectangle {
            visible: shell.gameRunning && !win.modalOpen
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.leftMargin: 32
            anchors.topMargin: win.topBarRevealed ? 92 : 24
            height: 36
            width: runTxt.implicitWidth + 28
            radius: 18
            color: shell.panelColor
            border.width: 1
            border.color: shell.accentColor
            z: 63

            Text {
                id: runTxt
                anchors.centerIn: parent
                text: "Playing: " + shell.runningGameTitle + "  \u00b7  " + shell.guideChordLabel
                      + (shell.fallbackEnabled ? (" / " + shell.fallbackChordLabel) : "") + ": Quick Guide"
                color: shell.fgColor
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }

            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: shell.openQuickGuideOverlay()
            }
        }

        // Hold-Select Quit Progress OSD Banner (shown ONLY while Select is held in game)
        Rectangle {
            visible: shell.holdSelectProgress > 0.01 && !win.modalOpen
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: win.topBarRevealed ? 132 : 70
            width: 360
            height: 40
            radius: 20
            color: shell.panelColor
            border.width: 2
            border.color: "#ef4444"
            z: 66

            Rectangle {
                anchors.left: parent.left
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                radius: 20
                width: parent.width * Math.min(1.0, Math.max(0.0, shell.holdSelectProgress))
                color: "#66ef4444"
            }

            Text {
                anchors.centerIn: parent
                text: "Hold Select to quit " + shell.runningGameTitle + "\u2026"
                color: "#fecaca"
                font.pixelSize: 12
                font.weight: Font.Bold
            }
        }

        // Quiet Toast Notification
        Rectangle {
            visible: shell.toastText.length > 0
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: win.topBarRevealed ? 86 : 26
            width: toastLabel.implicitWidth + 32
            height: 36
            radius: 18
            color: shell.panelColor
            border.width: 1
            border.color: shell.accentColor
            z: 65

            Text {
                id: toastLabel
                anchors.centerIn: parent
                text: shell.toastText
                color: shell.fgColor
                font.pixelSize: 13
                font.weight: Font.Medium
            }
        }
    }

    // First-Launch Non-Destructive v0.5.x Migration Modal
    MigrationDialog {}

    // Item Detail Preview Modal (Enter / A / Click on focused cover)
    ItemDetailModal {
        open: win.detailOpen
        onCloseRequested: win.detailOpen = false
    }

    // Settings, Theme, Codec Diagnostics, log viewer & Controller Diagnostics
    AboutDialog {
        id: aboutDialog
        open: win.settingsOpen
        suspended: win.controllerSettingsOpen || shell.steamSilentGuardOpen || shell.updateModalOpen
        onCloseRequested: win.settingsOpen = false
        onRequestControllerSettings: win.controllerSettingsOpen = true
    }

    // Home Quick Guide Stub (Guide / Fallback chord while at Home until Phase 4)
    HomeQuickGuideModal {
        open: win.homeQuickGuideOpen
        onCloseRequested: win.homeQuickGuideOpen = false
        onOpenDiagnosticsRequested: win.openSettings(1)
        onOpenControllerSettingsRequested: win.controllerSettingsOpen = true
        onExitRequested: {
            win.powerFocusIdx = 0
            win.powerOpen = true
        }
    }

    // Minimal Temporary Controller Settings Modal (Phase 2.1: 8BitDo Mode, Remap, Chords, Hold-Select)
    ControllerSettingsModal {
        open: win.controllerSettingsOpen
        onCloseRequested: win.controllerSettingsOpen = false
    }

    // One-Time Permission-First Steam Silent Startup Config Guard (Phase 2.2)
    SteamSilentConfigModal {}

    // GitHub Self-Updater Confirmation Modal (LocalEClown/BuildSlateOS)
    UpdateModal {
        windowX: win.x
        windowY: win.y
        windowWidth: win.width
        windowHeight: win.height
    }

    // Fallback Force Close Confirmation Modal inside Main.qml (if overlay window is unavailable)
    Item {
        visible: win.forceCloseOpen
        anchors.fill: parent
        z: 95
        focus: visible

        Keys.onEscapePressed: shell.cancelForceCloseGame()
        Keys.onLeftPressed: win.forceFocusIdx = 0
        Keys.onRightPressed: win.forceFocusIdx = 1
        Keys.onReturnPressed: win.forceFocusIdx === 1 ? shell.confirmForceCloseGame() : shell.cancelForceCloseGame()
        Keys.onEnterPressed: win.forceFocusIdx === 1 ? shell.confirmForceCloseGame() : shell.cancelForceCloseGame()

        Rectangle {
            anchors.fill: parent
            color: Qt.rgba(0.03, 0.04, 0.07, 0.84)
            MouseArea {
                anchors.fill: parent
                onClicked: shell.cancelForceCloseGame()
            }
        }

        Rectangle {
            anchors.centerIn: parent
            width: 480
            height: fcCol.implicitHeight + 48
            radius: 20
            color: shell.surfaceColor
            border.width: 2
            border.color: "#f87171"

            MouseArea { anchors.fill: parent }

            Column {
                id: fcCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 24
                spacing: 14

                Text {
                    text: "Force close " + shell.runningGameTitle + "?"
                    color: shell.fgColor
                    font.pixelSize: 22
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                }

                Text {
                    width: parent.width
                    text: "The game did not exit cleanly after Hold-Select / SIGTERM. Force close only the game process and restore BuildSlateOS focus?"
                    color: shell.fg2Color
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }

                Row {
                    spacing: 12

                    Rectangle {
                        width: 170
                        height: 42
                        radius: 10
                        color: win.forceFocusIdx === 0 ? shell.accentColor : shell.glassColor
                        border.width: win.forceFocusIdx === 0 ? 2 : 1
                        border.color: win.forceFocusIdx === 0 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            anchors.centerIn: parent
                            text: "Keep Playing (B)"
                            color: win.forceFocusIdx === 0 ? "#090c12" : shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: shell.cancelForceCloseGame()
                        }
                    }

                    Rectangle {
                        width: 170
                        height: 42
                        radius: 10
                        color: win.forceFocusIdx === 1 ? "#ef4444" : "#33ef4444"
                        border.width: win.forceFocusIdx === 1 ? 2 : 1
                        border.color: win.forceFocusIdx === 1 ? "#ffffff" : "#f87171"

                        Text {
                            anchors.centerIn: parent
                            text: "Force Close (A)"
                            color: "#ffffff"
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: shell.confirmForceCloseGame()
                        }
                    }
                }
            }
        }
    }

    // Clean Windowed Power / Exit Confirmation Modal
    Item {
        visible: win.powerOpen
        anchors.fill: parent
        z: 90
        focus: visible

        Keys.onEscapePressed: win.powerOpen = false
        Keys.onLeftPressed: win.powerFocusIdx = 0
        Keys.onRightPressed: win.powerFocusIdx = 1
        Keys.onReturnPressed: win.powerFocusIdx === 0 ? shell.quitApp() : (win.powerOpen = false)
        Keys.onEnterPressed: win.powerFocusIdx === 0 ? shell.quitApp() : (win.powerOpen = false)

        Rectangle {
            anchors.fill: parent
            color: Qt.rgba(0.03, 0.04, 0.07, 0.80)
            MouseArea {
                anchors.fill: parent
                onClicked: win.powerOpen = false
            }
        }

        Rectangle {
            anchors.centerIn: parent
            width: 380
            height: powerCol.implicitHeight + 48
            radius: 18
            color: shell.surfaceColor
            border.width: 1
            border.color: shell.glassBorderColor

            MouseArea { anchors.fill: parent }

            Column {
                id: powerCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 24
                spacing: 14

                Text {
                    text: "Exit " + shell.productName + "?"
                    color: shell.fgColor
                    font.pixelSize: 20
                    font.weight: Font.Bold
                }

                Text {
                    width: parent.width
                    text: "Close the windowed Phase 2 BuildSlateOS preview and return to your Plasma desktop."
                    color: shell.fg2Color
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }

                Row {
                    spacing: 10

                    Rectangle {
                        width: 140
                        height: 40
                        radius: 10
                        color: shell.accentColor
                        border.width: win.powerFocusIdx === 0 ? 2 : 0
                        border.color: "#ffffff"

                        Text {
                            anchors.centerIn: parent
                            text: "Exit Window (A)"
                            color: "#090c12"
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: shell.quitApp()
                        }
                    }

                    Rectangle {
                        width: 110
                        height: 40
                        radius: 10
                        color: shell.glassColor
                        border.width: win.powerFocusIdx === 1 ? 2 : 1
                        border.color: win.powerFocusIdx === 1 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            anchors.centerIn: parent
                            text: "Cancel (B)"
                            color: shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.Medium
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: win.powerOpen = false
                        }
                    }
                }
            }
        }
    }
}

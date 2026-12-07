import QtQuick

Item {
    id: root
    property bool activeZone: false
    property bool revealed: false
    property int focusedActionIndex: 0
    signal requestSystemControl()
    signal requestSettings()
    signal requestPower()

    property string clockTime: ""
    property string clockDate: ""

    readonly property int tabCount: shell.filterTabs.length
    // Right keyboard/pad-focusable icon actions after filter tabs: System Controls, Settings, Power
    readonly property int totalItems: tabCount + 3

    height: Math.max(88, 84 + shell.topbarHudY)
    opacity: (revealed && shell.topbarHudVisible) ? 1.0 : 0.0
    y: revealed ? 0 : -18
    visible: shell.topbarHudVisible && opacity > 0.01

    Behavior on opacity {
        NumberAnimation { duration: 220; easing.type: Easing.OutCubic }
    }
    Behavior on y {
        NumberAnimation { duration: 220; easing.type: Easing.OutCubic }
    }

    function activateIndex(idx) {
        if (idx < tabCount) {
            shell.setActiveFilter(shell.filterTabs[idx])
        } else if (idx === tabCount) {
            root.requestSystemControl()
        } else if (idx === tabCount + 1) {
            root.requestSettings()
        } else if (idx === tabCount + 2) {
            root.requestPower()
        }
    }

    function _updateClock() {
        var now = new Date()
        clockTime = Qt.formatTime(now, shell.clock24h ? "HH:mm" : "hh:mm AP")
        clockDate = Qt.formatDate(now, "ddd, MMM d")
    }

    Component.onCompleted: _updateClock()

    Connections {
        target: shell
        function onThemeChanged() { root._updateClock() }
    }

    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: root._updateClock()
    }

    // Subtle top gradient backdrop when revealed (matches v0.5.8 top bar clarity)
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.rgba(0.03, 0.04, 0.08, 0.72) }
            GradientStop { position: 1.0; color: "transparent" }
        }
    }

    // Exact v0.5.8 `#top` inner layout (`padding: 28px var(--margin-left)`) + HUD x/y offset
    Item {
        id: topInner
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.leftMargin: shell.marginLeft
        anchors.rightMargin: shell.marginLeft
        anchors.topMargin: 28
        height: 44

        transform: Translate {
            x: shell.topbarHudX
            y: shell.topbarHudY
        }

        // Left: Exact v0.5.8 pill filter chips
        Row {
            id: tabsRow
            anchors.left: parent.left
            anchors.right: rightCluster.left
            anchors.verticalCenter: parent.verticalCenter
            anchors.rightMargin: 24
            spacing: 8
            clip: implicitWidth > width

            Repeater {
                model: shell.filterTabs

                delegate: Item {
                    id: tabWrap
                    required property string modelData
                    required property int index

                    readonly property bool isSelected: shell.activeFilter === modelData
                    readonly property bool isFocused: root.activeZone && root.focusedActionIndex === index

                    width: tabPill.width
                    height: 44

                    // Crisp outer keyboard focus ring matching v0.5.8 `.chip.keyfocus`
                    Rectangle {
                        visible: tabWrap.isFocused
                        anchors.centerIn: tabPill
                        width: tabPill.width + 8
                        height: tabPill.height + 8
                        radius: 22
                        color: "transparent"
                        border.width: 2
                        border.color: shell.accentColor
                    }

                    Rectangle {
                        id: tabPill
                        anchors.centerIn: parent
                        height: 36
                        width: tabLabel.implicitWidth + 36
                        radius: 18
                        color: tabWrap.isSelected
                               ? shell.accentColor
                               : (tabMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.14) : shell.glassColor)
                        border.width: tabWrap.isSelected ? 0 : 1
                        border.color: tabWrap.isFocused ? shell.accentColor : shell.glassBorderColor

                        // Horizontal dual-accent gradient when active
                        Rectangle {
                            anchors.fill: parent
                            radius: 18
                            visible: tabWrap.isSelected
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: shell.accentColor }
                                GradientStop { position: 1.0; color: shell.accent2Color }
                            }
                        }

                        Text {
                            id: tabLabel
                            anchors.centerIn: parent
                            text: tabWrap.modelData
                            color: tabWrap.isSelected ? "#090c12" : shell.fgColor
                            opacity: tabWrap.isSelected ? 1.0 : 0.88
                            font.pixelSize: 14
                            font.weight: tabWrap.isSelected ? Font.Bold : Font.DemiBold
                        }

                        MouseArea {
                            id: tabMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: shell.setActiveFilter(tabWrap.modelData)
                        }
                    }
                }
            }
        }

        // Right: Exact v0.5.8 `#top-right` (`gap: 14px`) -> Clock, Status Icons (controller + audio), 45x38 Settings & Power
        Row {
            id: rightCluster
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 14

            // `#clock-widget` with fontSize = shell.clockFontSize (19) and date = 0.78em (~15)
            Row {
                visible: shell.showClock || shell.showDate
                anchors.verticalCenter: parent.verticalCenter
                spacing: 10
                leftPadding: 8
                rightPadding: 8

                transform: Translate {
                    x: shell.clockHudX
                    y: shell.clockHudY
                }

                Text {
                    visible: shell.showClock
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.clockTime
                    color: shell.fgColor
                    font.pixelSize: shell.clockFontSize
                    font.weight: Font.Bold
                    font.letterSpacing: 0.3
                }

                Text {
                    visible: shell.showDate
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.clockDate
                    color: shell.fg2Color
                    font.pixelSize: Math.max(10, Math.round(shell.clockFontSize * 0.78))
                    font.weight: Font.Medium
                }
            }

            // `#status-icons`: Controller connected indicator + Speaker Mute toggle (34x34, radius 10)
            Row {
                id: statusIconsRow
                visible: shell.showStatusIcons
                anchors.verticalCenter: parent.verticalCenter
                spacing: 8

                // Controller indicator badge (exact v0.5.8 `.st-icon.active`)
                Rectangle {
                    visible: shell.controllerConnected
                    width: 34
                    height: 34
                    radius: 10
                    color: shell.glassColor
                    border.width: 1
                    border.color: shell.glassBorderColor
                    anchors.verticalCenter: parent.verticalCenter

                    Image {
                        anchors.centerIn: parent
                        width: 17
                        height: 17
                        source: shell.topControllerIconUri
                        sourceSize: Qt.size(34, 34)
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }
                }

                // Launcher Audio Mute / Unmute button (exact v0.5.8 `#st-mute-btn`)
                Rectangle {
                    width: 34
                    height: 34
                    radius: 10
                    color: audioMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.16) : shell.glassColor
                    border.width: 1
                    border.color: audioMouse.containsMouse ? shell.accentColor : shell.glassBorderColor
                    anchors.verticalCenter: parent.verticalCenter

                    Image {
                        anchors.centerIn: parent
                        width: 17
                        height: 17
                        source: shell.topAudioIconUri
                        sourceSize: Qt.size(34, 34)
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }

                    MouseArea {
                        id: audioMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: shell.toggleAudioEnabled()
                    }
                }

                // System Control Center pill (Network / Audio / Brightness / Bluetooth)
                Rectangle {
                    id: sysCtrlBtn
                    readonly property bool isFocused: root.activeZone && root.focusedActionIndex === root.tabCount
                    width: 34
                    height: 34
                    radius: 10
                    color: (sysCtrlMouse.containsMouse || isFocused) ? Qt.rgba(1, 1, 1, 0.16) : shell.glassColor
                    border.width: isFocused ? 2 : 1
                    border.color: (isFocused || sysCtrlMouse.containsMouse) ? shell.accentColor : shell.glassBorderColor
                    anchors.verticalCenter: parent.verticalCenter

                    Row {
                        anchors.centerIn: parent
                        spacing: 2

                        Rectangle {
                            width: 3; height: 6; radius: 1.5
                            anchors.bottom: parent.bottom
                            color: shell.sysNetworkConnected ? shell.accentColor : shell.fg2Color
                        }
                        Rectangle {
                            width: 3; height: 10; radius: 1.5
                            anchors.bottom: parent.bottom
                            color: shell.sysNetworkConnected ? shell.accentColor : shell.fg2Color
                        }
                        Rectangle {
                            width: 3; height: 14; radius: 1.5
                            anchors.bottom: parent.bottom
                            color: shell.sysNetworkConnected ? shell.accentColor : Qt.rgba(1, 1, 1, 0.28)
                        }
                    }

                    MouseArea {
                        id: sysCtrlMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.requestSystemControl()
                    }
                }

                // Conditional Battery indicator pill (shown only on laptops / handhelds with a battery)
                Rectangle {
                    visible: shell.sysBatteryPresent
                    height: 34
                    width: batTxt.implicitWidth + 18
                    radius: 10
                    color: shell.glassColor
                    border.width: 1
                    border.color: shell.sysBatteryPercent <= 15 && !shell.sysBatteryCharging ? "#f87171" : shell.glassBorderColor
                    anchors.verticalCenter: parent.verticalCenter

                    Text {
                        id: batTxt
                        anchors.centerIn: parent
                        text: shell.sysBatteryPercent + "%" + (shell.sysBatteryCharging ? "\u26a1" : "")
                        color: shell.sysBatteryPercent <= 15 && !shell.sysBatteryCharging ? "#fca5a5" : shell.accentColor
                        font.pixelSize: 11
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.requestSystemControl()
                    }
                }
            }

            // `#settings-btn`: exact v0.5.8 `.top-icon-btn` (45x38, radius 11, 17x17 icon)
            Rectangle {
                id: settingsBtn
                readonly property bool isFocused: root.activeZone && root.focusedActionIndex === (root.tabCount + 1)
                width: 45
                height: 38
                radius: 11
                color: (settingsMouse.containsMouse || isFocused) ? Qt.rgba(1, 1, 1, 0.16) : shell.glassColor
                border.width: isFocused ? 2 : 1
                border.color: (isFocused || settingsMouse.containsMouse) ? shell.accentColor : shell.glassBorderColor
                anchors.verticalCenter: parent.verticalCenter

                Image {
                    anchors.centerIn: parent
                    width: 17
                    height: 17
                    source: shell.topSettingsIconUri
                    sourceSize: Qt.size(34, 34)
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }

                MouseArea {
                    id: settingsMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.requestSettings()
                }
            }

            // `#power-btn`: exact v0.5.8 `.top-icon-btn` (45x38, radius 11, 17x17 icon)
            Rectangle {
                id: powerBtn
                readonly property bool isFocused: root.activeZone && root.focusedActionIndex === (root.tabCount + 2)
                width: 45
                height: 38
                radius: 11
                color: (powerMouse.containsMouse || isFocused) ? Qt.rgba(1, 1, 1, 0.16) : shell.glassColor
                border.width: isFocused ? 2 : 1
                border.color: (isFocused || powerMouse.containsMouse) ? shell.accentColor : shell.glassBorderColor
                anchors.verticalCenter: parent.verticalCenter

                Image {
                    anchors.centerIn: parent
                    width: 17
                    height: 17
                    source: shell.topPowerIconUri
                    sourceSize: Qt.size(34, 34)
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }

                MouseArea {
                    id: powerMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.requestPower()
                }
            }
        }
    }
}

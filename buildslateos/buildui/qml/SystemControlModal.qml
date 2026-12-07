import QtQuick

Item {
    id: root
    property bool open: false
    signal closeRequested()

    property int activeTab: 0      // 0 = Audio & Display, 1 = Wi-Fi & Network, 2 = Bluetooth
    property int focusIdx: 0
    property string wifiPromptSsid: ""

    visible: open
    anchors.fill: parent
    z: 89
    focus: visible && wifiPromptSsid.length === 0

    onOpenChanged: {
        if (open) {
            focusIdx = 0
            wifiPromptSsid = ""
            wifiPassInput.text = ""
            shell.refreshSystemState()
        }
    }

    onActiveTabChanged: {
        focusIdx = 0
        if (activeTab === 1 && shell.sysWifiEnabled && shell.sysWifiNetworks.length === 0) {
            shell.scanWifiNetworks()
        }
    }

    function _itemCountForTab() {
        if (activeTab === 0) {
            // 0 = Volume slider, 1 = Mute toggle, 2 = Brightness (if available), then audio sinks
            var base = shell.sysBrightnessAvailable ? 3 : 2
            return base + (shell.sysAudioSinks ? shell.sysAudioSinks.length : 0)
        }
        if (activeTab === 1) {
            // 0 = Wi-Fi Radio toggle, 1 = Scan button, then Wi-Fi networks
            return 2 + (shell.sysWifiNetworks ? shell.sysWifiNetworks.length : 0)
        }
        // Tab 2: 0 = BT toggle, 1 = Refresh, then paired BT devices
        return 2 + (shell.sysBtDevices ? shell.sysBtDevices.length : 0)
    }

    function _activateFocused() {
        if (activeTab === 0) {
            if (focusIdx === 0) {
                shell.adjustSystemVolume(5)
                return
            }
            if (focusIdx === 1) {
                shell.toggleSystemMute()
                return
            }
            var sinkOffset = shell.sysBrightnessAvailable ? 3 : 2
            if (shell.sysBrightnessAvailable && focusIdx === 2) {
                shell.adjustSystemBrightness(10)
                return
            }
            var sIdx = focusIdx - sinkOffset
            if (shell.sysAudioSinks && sIdx >= 0 && sIdx < shell.sysAudioSinks.length) {
                shell.selectSystemAudioSink(shell.sysAudioSinks[sIdx].id)
            }
            return
        }

        if (activeTab === 1) {
            if (focusIdx === 0) {
                shell.setSystemWifiEnabled(!shell.sysWifiEnabled)
                return
            }
            if (focusIdx === 1) {
                shell.scanWifiNetworks()
                return
            }
            var wIdx = focusIdx - 2
            if (shell.sysWifiNetworks && wIdx >= 0 && wIdx < shell.sysWifiNetworks.length) {
                var net = shell.sysWifiNetworks[wIdx]
                if (net.secured && !net.active) {
                    root.wifiPromptSsid = net.ssid
                    wifiPassInput.text = ""
                    wifiPassInput.forceActiveFocus()
                } else {
                    shell.connectSystemWifi(net.ssid, "")
                }
            }
            return
        }

        if (activeTab === 2) {
            if (focusIdx === 0) {
                shell.setSystemBluetoothEnabled(!shell.sysBtEnabled)
                return
            }
            if (focusIdx === 1) {
                shell.refreshSystemState()
                return
            }
            var bIdx = focusIdx - 2
            if (shell.sysBtDevices && bIdx >= 0 && bIdx < shell.sysBtDevices.length) {
                var dev = shell.sysBtDevices[bIdx]
                shell.toggleBluetoothDevice(dev.mac, !dev.connected)
            }
        }
    }

    function _handleNav(action) {
        if (root.wifiPromptSsid.length > 0) {
            if (action === "b") {
                root.wifiPromptSsid = ""
                root.forceActiveFocus()
            } else if (action === "a") {
                var target = root.wifiPromptSsid
                var pwd = wifiPassInput.text
                root.wifiPromptSsid = ""
                wifiPassInput.text = ""
                shell.connectSystemWifi(target, pwd)
                root.forceActiveFocus()
            }
            return
        }

        if (action === "lb") {
            root.activeTab = (root.activeTab + 2) % 3
            return
        }
        if (action === "rb") {
            root.activeTab = (root.activeTab + 1) % 3
            return
        }
        if (action === "b") {
            root.closeRequested()
            return
        }

        // Left / Right adjusts sliders on Tab 0
        if (activeTab === 0 && (action === "left" || action === "right")) {
            var delta = action === "right" ? 5 : -5
            if (focusIdx === 0) {
                shell.adjustSystemVolume(delta)
                return
            }
            if (shell.sysBrightnessAvailable && focusIdx === 2) {
                shell.adjustSystemBrightness(delta)
                return
            }
        }

        var count = Math.max(1, root._itemCountForTab())
        if (action === "up") {
            root.focusIdx = (root.focusIdx + count - 1) % count
        } else if (action === "down") {
            root.focusIdx = (root.focusIdx + 1) % count
        } else if (action === "a") {
            root._activateFocused()
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.open)
                return
            root._handleNav(action)
        }
    }

    Keys.onEscapePressed: root._handleNav("b")
    Keys.onPressed: function(event) {
        if (root.wifiPromptSsid.length > 0)
            return
        if (event.key === Qt.Key_Q || event.key === Qt.Key_BracketLeft) {
            root._handleNav("lb")
            event.accepted = true
        } else if (event.key === Qt.Key_E || event.key === Qt.Key_BracketRight) {
            root._handleNav("rb")
            event.accepted = true
        } else if (event.key === Qt.Key_Up) {
            root._handleNav("up")
            event.accepted = true
        } else if (event.key === Qt.Key_Down) {
            root._handleNav("down")
            event.accepted = true
        } else if (event.key === Qt.Key_Left) {
            root._handleNav("left")
            event.accepted = true
        } else if (event.key === Qt.Key_Right) {
            root._handleNav("right")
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
        color: Qt.rgba(0.02, 0.03, 0.06, 0.82)
        MouseArea {
            anchors.fill: parent
            onClicked: root.closeRequested()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 72, 740)
        height: Math.min(parent.height - 64, 650)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            anchors.fill: parent
            anchors.margins: 24
            spacing: 14

            // Header
            Row {
                width: parent.width
                spacing: 12

                Column {
                    width: parent.width - 128
                    spacing: 3
                    Text {
                        text: "System Control Center"
                        color: shell.fgColor
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                    Text {
                        text: shell.sysNetworkSummary + "  \u00b7  " + shell.sysBtSummary
                              + (shell.sysBatteryPresent ? ("  \u00b7  Battery " + shell.sysBatteryPercent + "%") : "")
                        color: shell.accentColor
                        font.pixelSize: 12
                        elide: Text.ElideRight
                        width: parent.width
                    }
                }

                Rectangle {
                    width: 116
                    height: 36
                    radius: 10
                    color: shell.accentColor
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

            // Tab Strip
            Row {
                width: parent.width
                spacing: 10

                Repeater {
                    model: [
                        { idx: 0, label: "Audio & Display" },
                        { idx: 1, label: "Wi-Fi & Network" },
                        { idx: 2, label: "Bluetooth" }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool selected: root.activeTab === modelData.idx
                        height: 34
                        width: tLbl.implicitWidth + 28
                        radius: 17
                        color: selected ? shell.accentColor : shell.glassColor
                        border.width: selected ? 0 : 1
                        border.color: shell.glassBorderColor

                        Text {
                            id: tLbl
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
                    text: "LB / RB or Q / E"
                    color: shell.fg2Color
                    font.pixelSize: 11
                    anchors.verticalCenter: parent.verticalCenter
                }
            }

            Rectangle { width: parent.width; height: 1; color: shell.glassBorderColor }

            // Body
            Flickable {
                width: parent.width
                height: parent.height - 134
                contentWidth: width
                contentHeight: activeTab === 0 ? audioCol.implicitHeight : (activeTab === 1 ? wifiCol.implicitHeight : btCol.implicitHeight)
                clip: true
                boundsBehavior: Flickable.StopAtBounds

                // TAB 0: Audio & Display
                Column {
                    id: audioCol
                    visible: root.activeTab === 0
                    width: parent.width
                    spacing: 12

                    // Master Volume Row
                    Rectangle {
                        width: parent.width
                        height: 82
                        radius: 14
                        color: shell.baseColor
                        border.width: root.focusIdx === 0 ? 2 : 1
                        border.color: root.focusIdx === 0 ? shell.accentColor : shell.glassBorderColor

                        Column {
                            anchors.fill: parent
                            anchors.margins: 14
                            spacing: 10

                            Row {
                                width: parent.width
                                spacing: 10

                                Text {
                                    text: "Master Volume (PipeWire): " + (shell.sysMuted ? "Muted" : (shell.sysVolume + "%"))
                                    color: shell.fgColor
                                    font.pixelSize: 14
                                    font.weight: Font.Bold
                                    width: parent.width - 130
                                }

                                Row {
                                    spacing: 8
                                    Rectangle {
                                        width: 56; height: 26; radius: 8; color: shell.glassColor; border.width: 1; border.color: shell.glassBorderColor
                                        Text { anchors.centerIn: parent; text: "-5%"; color: shell.fgColor; font.pixelSize: 11; font.weight: Font.Bold }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { root.focusIdx = 0; shell.adjustSystemVolume(-5) } }
                                    }
                                    Rectangle {
                                        width: 56; height: 26; radius: 8; color: shell.glassColor; border.width: 1; border.color: shell.glassBorderColor
                                        Text { anchors.centerIn: parent; text: "+5%"; color: shell.fgColor; font.pixelSize: 11; font.weight: Font.Bold }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { root.focusIdx = 0; shell.adjustSystemVolume(5) } }
                                    }
                                }
                            }

                            Rectangle {
                                width: parent.width
                                height: 10
                                radius: 5
                                color: Qt.rgba(1, 1, 1, 0.12)

                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    width: Math.round(parent.width * Math.max(0, Math.min(100, shell.sysVolume)) / 100.0)
                                    radius: 5
                                    color: shell.sysMuted ? "#94a3b8" : shell.accentColor
                                }
                            }
                        }
                    }

                    // Mute Toggle
                    Rectangle {
                        width: parent.width
                        height: 46
                        radius: 12
                        color: root.focusIdx === 1 ? shell.accentColor : shell.glassColor
                        border.width: root.focusIdx === 1 ? 2 : 1
                        border.color: root.focusIdx === 1 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            anchors.centerIn: parent
                            text: shell.sysMuted ? "Unmute System Audio (A)" : "Mute System Audio (A)"
                            color: root.focusIdx === 1 ? "#090c12" : shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.focusIdx = 1
                                shell.toggleSystemMute()
                            }
                        }
                    }

                    // Brightness (only shown when hardware backlight exists)
                    Rectangle {
                        visible: shell.sysBrightnessAvailable
                        width: parent.width
                        height: 82
                        radius: 14
                        color: shell.baseColor
                        border.width: root.focusIdx === 2 ? 2 : 1
                        border.color: root.focusIdx === 2 ? shell.accentColor : shell.glassBorderColor

                        Column {
                            anchors.fill: parent
                            anchors.margins: 14
                            spacing: 10

                            Row {
                                width: parent.width
                                spacing: 10
                                Text {
                                    text: "Display Brightness: " + shell.sysBrightness + "%"
                                    color: shell.fgColor
                                    font.pixelSize: 14
                                    font.weight: Font.Bold
                                    width: parent.width - 130
                                }
                                Row {
                                    spacing: 8
                                    Rectangle {
                                        width: 56; height: 26; radius: 8; color: shell.glassColor; border.width: 1; border.color: shell.glassBorderColor
                                        Text { anchors.centerIn: parent; text: "-10%"; color: shell.fgColor; font.pixelSize: 11; font.weight: Font.Bold }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { root.focusIdx = 2; shell.adjustSystemBrightness(-10) } }
                                    }
                                    Rectangle {
                                        width: 56; height: 26; radius: 8; color: shell.glassColor; border.width: 1; border.color: shell.glassBorderColor
                                        Text { anchors.centerIn: parent; text: "+10%"; color: shell.fgColor; font.pixelSize: 11; font.weight: Font.Bold }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { root.focusIdx = 2; shell.adjustSystemBrightness(10) } }
                                    }
                                }
                            }

                            Rectangle {
                                width: parent.width
                                height: 10
                                radius: 5
                                color: Qt.rgba(1, 1, 1, 0.12)
                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    width: Math.round(parent.width * Math.max(0, Math.min(100, shell.sysBrightness)) / 100.0)
                                    radius: 5
                                    color: shell.accent2Color
                                }
                            }
                        }
                    }

                    Text {
                        text: "Audio Output Devices"
                        color: shell.accentColor
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }

                    Text {
                        visible: !shell.sysAudioSinks || shell.sysAudioSinks.length === 0
                        text: "No selectable PipeWire/PulseAudio sinks reported."
                        color: shell.fg2Color
                        font.pixelSize: 12
                    }

                    Repeater {
                        model: shell.sysAudioSinks
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            readonly property int itemIdx: (shell.sysBrightnessAvailable ? 3 : 2) + index
                            readonly property bool focused: root.focusIdx === itemIdx
                            width: audioCol.width
                            height: 46
                            radius: 12
                            color: focused ? shell.accentColor : (modelData.active ? "#244ade80" : shell.glassColor)
                            border.width: focused ? 2 : 1
                            border.color: focused ? "#ffffff" : (modelData.active ? "#4ade80" : shell.glassBorderColor)

                            Row {
                                anchors.fill: parent
                                anchors.margins: 14
                                spacing: 10

                                Text {
                                    width: parent.width - 80
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.name
                                    color: focused ? "#090c12" : shell.fgColor
                                    font.pixelSize: 13
                                    font.weight: modelData.active ? Font.Bold : Font.Medium
                                    elide: Text.ElideRight
                                }

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.active ? "Active" : "Select"
                                    color: focused ? "#090c12" : (modelData.active ? "#4ade80" : shell.fg2Color)
                                    font.pixelSize: 11
                                    font.weight: Font.Bold
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = itemIdx
                                    shell.selectSystemAudioSink(modelData.id)
                                }
                            }
                        }
                    }
                }

                // TAB 1: Wi-Fi & Network
                Column {
                    id: wifiCol
                    visible: root.activeTab === 1
                    width: parent.width
                    spacing: 10

                    Row {
                        width: parent.width
                        spacing: 10

                        Rectangle {
                            height: 40
                            width: wfTogTxt.implicitWidth + 28
                            radius: 11
                            color: root.focusIdx === 0 ? shell.accentColor : (shell.sysWifiEnabled ? "#244ade80" : shell.glassColor)
                            border.width: root.focusIdx === 0 ? 2 : 1
                            border.color: root.focusIdx === 0 ? "#ffffff" : (shell.sysWifiEnabled ? "#4ade80" : shell.glassBorderColor)

                            Text {
                                id: wfTogTxt
                                anchors.centerIn: parent
                                text: "Wi-Fi Radio: " + (shell.sysWifiEnabled ? "ON" : "OFF")
                                color: root.focusIdx === 0 ? "#090c12" : shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = 0
                                    shell.setSystemWifiEnabled(!shell.sysWifiEnabled)
                                }
                            }
                        }

                        Rectangle {
                            height: 40
                            width: wfScanTxt.implicitWidth + 28
                            radius: 11
                            color: root.focusIdx === 1 ? shell.accentColor : shell.glassColor
                            border.width: root.focusIdx === 1 ? 2 : 1
                            border.color: root.focusIdx === 1 ? "#ffffff" : shell.accentColor

                            Text {
                                id: wfScanTxt
                                anchors.centerIn: parent
                                text: shell.sysWifiScanning ? "Scanning\u2026" : "Scan Nearby Networks"
                                color: root.focusIdx === 1 ? "#090c12" : shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = 1
                                    shell.scanWifiNetworks()
                                }
                            }
                        }
                    }

                    // Inline Password Prompt for Secured Wi-Fi
                    Rectangle {
                        visible: root.wifiPromptSsid.length > 0
                        width: parent.width
                        height: 98
                        radius: 12
                        color: shell.baseColor
                        border.width: 2
                        border.color: shell.accentColor

                        Column {
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 8

                            Text {
                                text: "Enter Wi-Fi password for '" + root.wifiPromptSsid + "' (Enter to connect, Esc to cancel):"
                                color: shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }

                            Row {
                                width: parent.width
                                spacing: 8

                                Rectangle {
                                    width: parent.width - 178
                                    height: 36
                                    radius: 8
                                    color: shell.surfaceColor
                                    border.width: 1
                                    border.color: shell.accentColor

                                    TextInput {
                                        id: wifiPassInput
                                        anchors.fill: parent
                                        anchors.margins: 8
                                        color: shell.fgColor
                                        echoMode: TextInput.Password
                                        font.pixelSize: 13
                                        onAccepted: root._handleNav("a")
                                        Keys.onEscapePressed: root._handleNav("b")
                                    }
                                }

                                Rectangle {
                                    width: 84; height: 36; radius: 8; color: shell.accentColor
                                    Text { anchors.centerIn: parent; text: "Connect"; color: "#090c12"; font.pixelSize: 12; font.weight: Font.Bold }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root._handleNav("a") }
                                }

                                Rectangle {
                                    width: 78; height: 36; radius: 8; color: shell.glassColor; border.width: 1; border.color: shell.glassBorderColor
                                    Text { anchors.centerIn: parent; text: "Cancel"; color: shell.fgColor; font.pixelSize: 12 }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root._handleNav("b") }
                                }
                            }
                        }
                    }

                    Text {
                        visible: !shell.sysWifiNetworks || shell.sysWifiNetworks.length === 0
                        text: shell.sysWifiEnabled
                              ? "Click 'Scan Nearby Networks' to list available Wi-Fi access points."
                              : "Turn Wi-Fi ON to scan and connect to wireless networks."
                        color: shell.fg2Color
                        font.pixelSize: 12
                    }

                    Repeater {
                        model: shell.sysWifiNetworks
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            readonly property int itemIdx: 2 + index
                            readonly property bool focused: root.focusIdx === itemIdx
                            width: wifiCol.width
                            height: 48
                            radius: 12
                            color: focused ? shell.accentColor : (modelData.active ? "#244ade80" : shell.glassColor)
                            border.width: focused ? 2 : 1
                            border.color: focused ? "#ffffff" : (modelData.active ? "#4ade80" : shell.glassBorderColor)

                            Row {
                                anchors.fill: parent
                                anchors.margins: 14
                                spacing: 10

                                Text {
                                    width: parent.width - 170
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.ssid
                                    color: focused ? "#090c12" : shell.fgColor
                                    font.pixelSize: 13
                                    font.weight: modelData.active ? Font.Bold : Font.Medium
                                    elide: Text.ElideRight
                                }

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.signal + "%  \u00b7  " + (modelData.active ? "Connected" : modelData.security)
                                    color: focused ? "#090c12" : (modelData.active ? "#4ade80" : shell.fg2Color)
                                    font.pixelSize: 11
                                    font.weight: Font.DemiBold
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = itemIdx
                                    root._activateFocused()
                                }
                            }
                        }
                    }
                }

                // TAB 2: Bluetooth
                Column {
                    id: btCol
                    visible: root.activeTab === 2
                    width: parent.width
                    spacing: 10

                    Row {
                        width: parent.width
                        spacing: 10

                        Rectangle {
                            height: 40
                            width: btTogTxt.implicitWidth + 28
                            radius: 11
                            color: root.focusIdx === 0 ? shell.accentColor : (shell.sysBtEnabled ? "#244ade80" : shell.glassColor)
                            border.width: root.focusIdx === 0 ? 2 : 1
                            border.color: root.focusIdx === 0 ? "#ffffff" : (shell.sysBtEnabled ? "#4ade80" : shell.glassBorderColor)

                            Text {
                                id: btTogTxt
                                anchors.centerIn: parent
                                text: "Bluetooth Adapter: " + (shell.sysBtEnabled ? "ON" : "OFF")
                                color: root.focusIdx === 0 ? "#090c12" : shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = 0
                                    shell.setSystemBluetoothEnabled(!shell.sysBtEnabled)
                                }
                            }
                        }

                        Rectangle {
                            height: 40
                            width: btRefTxt.implicitWidth + 28
                            radius: 11
                            color: root.focusIdx === 1 ? shell.accentColor : shell.glassColor
                            border.width: root.focusIdx === 1 ? 2 : 1
                            border.color: root.focusIdx === 1 ? "#ffffff" : shell.accentColor

                            Text {
                                id: btRefTxt
                                anchors.centerIn: parent
                                text: "Refresh Paired Devices"
                                color: root.focusIdx === 1 ? "#090c12" : shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.Bold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = 1
                                    shell.refreshSystemState()
                                }
                            }
                        }
                    }

                    Text {
                        visible: !shell.sysBtDevices || shell.sysBtDevices.length === 0
                        text: shell.sysBtAvailable
                              ? "No paired Bluetooth controllers or audio devices detected."
                              : "No Bluetooth adapter available on this PC."
                        color: shell.fg2Color
                        font.pixelSize: 12
                    }

                    Repeater {
                        model: shell.sysBtDevices
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            readonly property int itemIdx: 2 + index
                            readonly property bool focused: root.focusIdx === itemIdx
                            width: btCol.width
                            height: 48
                            radius: 12
                            color: focused ? shell.accentColor : (modelData.connected ? "#244ade80" : shell.glassColor)
                            border.width: focused ? 2 : 1
                            border.color: focused ? "#ffffff" : (modelData.connected ? "#4ade80" : shell.glassBorderColor)

                            Row {
                                anchors.fill: parent
                                anchors.margins: 14
                                spacing: 10

                                Text {
                                    width: parent.width - 140
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.name + "  (" + modelData.mac + ")"
                                    color: focused ? "#090c12" : shell.fgColor
                                    font.pixelSize: 13
                                    font.weight: modelData.connected ? Font.Bold : Font.Medium
                                    elide: Text.ElideRight
                                }

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.connected ? "Connected · Disconnect" : "Connect"
                                    color: focused ? "#090c12" : (modelData.connected ? "#4ade80" : shell.accentColor)
                                    font.pixelSize: 11
                                    font.weight: Font.Bold
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.focusIdx = itemIdx
                                    shell.toggleBluetoothDevice(modelData.mac, !modelData.connected)
                                }
                            }
                        }
                    }
                }
            }

            Text {
                width: parent.width
                text: "Pad: LB/RB Switch Tab · Up/Down Select · Left/Right Adjust Volume/Brightness · A Activate · B Close"
                color: shell.fg2Color
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }
        }
    }
}

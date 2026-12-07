import QtQuick

Item {
    id: root
    property bool paused: false

    // Base solid theme canvas — zero black flash while assets stream in
    Rectangle {
        anchors.fill: parent
        color: shell.baseColor
    }

    // Subtle focused game atmospheric tint matching v0.5.8
    Rectangle {
        anchors.fill: parent
        opacity: 0.42
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: shell.focusedColor }
            GradientStop { position: 0.65; color: shell.baseColor }
            GradientStop { position: 1.0; color: shell.baseColor }
        }
    }

    // Dual-buffer smooth static hero art crossfade (always stays visible beneath optional video)
    property bool _useLayerA: true
    property string _sourceA: ""
    property string _sourceB: ""

    function _syncHeroSource(url) {
        var staticUrl = shell.focusedHeroIsAnimated ? "" : url
        if (staticUrl === (_useLayerA ? _sourceA : _sourceB))
            return
        if (_useLayerA) {
            _sourceB = staticUrl
            _useLayerA = false
        } else {
            _sourceA = staticUrl
            _useLayerA = true
        }
    }

    Component.onCompleted: _syncHeroSource(shell.focusedHeroUrl)

    Connections {
        target: shell
        function onFocusChanged() {
            root._syncHeroSource(shell.focusedHeroUrl)
        }
        function onThemeChanged() {
            root._syncHeroSource(shell.focusedHeroUrl)
        }
    }

    Image {
        id: heroImgA
        anchors.fill: parent
        source: root._sourceA
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        smooth: true
        opacity: (root._useLayerA && status === Image.Ready && !shell.focusedHeroIsAnimated) ? 0.94 : 0.0
        Behavior on opacity {
            NumberAnimation { duration: 190; easing.type: Easing.OutCubic }
        }
    }

    Image {
        id: heroImgB
        anchors.fill: parent
        source: root._sourceB
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        smooth: true
        opacity: (!root._useLayerA && status === Image.Ready && !shell.focusedHeroIsAnimated) ? 0.94 : 0.0
        Behavior on opacity {
            NumberAnimation { duration: 190; easing.type: Easing.OutCubic }
        }
    }

    // Animated WebP / GIF hero support (e.g. SteamGridDB animated heroes)
    AnimatedImage {
        id: animatedHero
        anchors.fill: parent
        visible: shell.focusedHeroIsAnimated
        source: shell.focusedHeroIsAnimated ? shell.focusedHeroUrl : ""
        playing: visible && !root.paused && Qt.application.active
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        smooth: true
        opacity: (visible && status === AnimatedImage.Ready) ? 0.94 : 0.0
        Behavior on opacity {
            NumberAnimation { duration: 190; easing.type: Easing.OutCubic }
        }
    }

    // Safe dynamically-loaded QtMultimedia layer — never crashes QML if QtMultimedia is missing
    Loader {
        id: videoLoader
        anchors.fill: parent
        active: shell.shouldPlayHeroVideo && !root.paused && Qt.application.active && shell.focusedVideoUrl.length > 0
        source: active ? "HeroVideoLayer.qml" : ""

        onLoaded: {
            if (item) {
                item.paused = Qt.binding(function() { return root.paused || !Qt.application.active })
            }
        }

        onStatusChanged: {
            if (status === Loader.Error && shell.shouldPlayHeroVideo) {
                shell.reportHeroVideoFailure(
                    shell.activeVideoKey,
                    "QtMultimedia QML module failed to load (ensure qt6-qtmultimedia is installed)"
                )
            }
        }
    }

    // Lightweight v0.5.8 readability scrims respecting user's bgDimmer (ZERO Gaussian blur shaders)
    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.03, 0.06, Math.max(0.18, shell.bgDimmer * 0.72))
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: Qt.rgba(0.03, 0.04, 0.07, 0.78) }
            GradientStop { position: 0.40; color: Qt.rgba(0.03, 0.04, 0.07, 0.34) }
            GradientStop { position: 0.75; color: Qt.rgba(0.03, 0.04, 0.07, 0.10) }
            GradientStop { position: 1.0; color: Qt.rgba(0.03, 0.04, 0.07, 0.30) }
        }
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Vertical
            GradientStop { position: 0.0; color: Qt.rgba(0.03, 0.04, 0.07, 0.48) }
            GradientStop { position: 0.20; color: Qt.rgba(0.03, 0.04, 0.07, 0.04) }
            GradientStop { position: 0.68; color: Qt.rgba(0.03, 0.04, 0.07, 0.38) }
            GradientStop { position: 1.0; color: shell.baseColor }
        }
    }
}

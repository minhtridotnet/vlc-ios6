ARCHS = armv7
export IPHONEOS_DEPLOYMENT_TARGET = 6.1
TARGET = iphone:clang:8.4:6.1
ifeq ($(wildcard $(THEOS)/sdks/iPhoneOS8.4.sdk),)
TARGET = iphone:clang:9.3:6.1
endif
_THEOS_PLATFORM_DPKG_DEB_COMPRESSION = gzip

include $(THEOS)/makefiles/common.mk

APPLICATION_NAME = VLC6
VLC6_INSTALL_PATH = /Applications
VLC6_FILES = $(filter-out Sources/VLCBox% Sources/VLCCloud% Sources/VLCDropbox% \
    Sources/VLCGoogleDrive% Sources/VLCOneDrive% Sources/VLCFirstStepsFourth%, \
    $(wildcard Sources/*.m)) SharedSources/MLMediaLibrary+playlist.m PAPasscode/PAPasscodeViewController.m
VLC6_RESOURCE_DIRS = External/Resources
VLC6_FRAMEWORKS = UIKit Foundation Security MobileCoreServices Accelerate SystemConfiguration \
    MessageUI CoreGraphics CFNetwork AVFoundation MediaPlayer AssetsLibrary CoreText CoreData \
    QuartzCore AudioToolbox OpenGLES CoreMedia CoreVideo CoreAudio
VLC6_WEAK_FRAMEWORKS = VideoToolbox
VLC6_LIBRARIES = xml2 bz2 sqlite3 iconv z c++ resolv
VLC6_CFLAGS = -fobjc-arc -fblocks -ISources -ISharedSources -IPAPasscode -IExternal/include \
    -I$(SYSROOT)/usr/include/libxml2 -include "Sources/VLC for iOS-Prefix.pch" \
    -Wno-error -Wno-deprecated-declarations
VLC6_LDFLAGS = -ObjC -Wl,-no_pie -LExternal/lib -lMediaLibraryKit -lMobileVLCKit -lVLCDependencies \
    @External/lib/vlc-link.flags

include $(THEOS_MAKE_PATH)/application.mk

.PHONY: dependencies
before-all:: dependencies
	python3 build-support/resources.py

dependencies:
	python3 build-support/dependencies.py "$(TARGET)"

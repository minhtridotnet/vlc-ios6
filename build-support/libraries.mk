ARCHS = armv7
include $(THEOS)/makefiles/common.mk
include inputs.mk

LIBRARY_NAME = libMobileVLCKit libMediaLibraryKit libVLCDependencies
THEOS_LINKAGE_TYPE = static
ADDITIONAL_CFLAGS = -Iinclude -I$(SYSROOT)/usr/include/libxml2 -Wno-error -Wno-deprecated-declarations
libMobileVLCKit_CFLAGS += -fobjc-arc -fblocks -DMOBILEVLCKIT -DVLCKIT_IOS
libMediaLibraryKit_CFLAGS += -fobjc-arc -fblocks
libVLCDependencies_CFLAGS += -fobjc-arc -fblocks
libMobileVLCKit_CCFLAGS = -std=c++11

include $(THEOS_MAKE_PATH)/library.mk

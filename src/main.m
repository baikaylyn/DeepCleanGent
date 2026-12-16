//
//  main.m
//  DeepCleanGent
//
//  最小原生外壳：启动本地 Python 服务（127.0.0.1 随机端口），用 WKWebView 打开。
//

#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

@interface AppDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate>
@property (strong) NSWindow *window;
@property (strong) WKWebView *webView;
@property (strong) NSTask *serverTask;
@property (strong) NSFileHandle *logHandle;
@property (copy) NSString *portFile;
@property (copy) NSString *logPath;
@end

@implementation AppDelegate

- (NSString *)supportDir {
    NSString *dir = [NSHomeDirectory() stringByAppendingPathComponent:
                     @"Library/Application Support/DeepCleanGent"];
    [[NSFileManager defaultManager] createDirectoryAtPath:dir
                              withIntermediateDirectories:YES attributes:nil error:NULL];
    return dir;
}

- (void)appendLog:(NSString *)line {
    if (!self.logHandle) {
        NSString *path = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/DeepCleanGent.log"];
        NSFileManager *fm = [NSFileManager defaultManager];
        if (![fm fileExistsAtPath:path]) [fm createFileAtPath:path contents:nil attributes:nil];
        self.logHandle = [NSFileHandle fileHandleForWritingAtPath:path];
        [self.logHandle seekToEndOfFile];
    }
    NSData *data = [[line stringByAppendingString:@"\n"] dataUsingEncoding:NSUTF8StringEncoding];
    [self.logHandle writeData:data];
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    [self buildMenu];
    [self createWindow];
    [self startServer];
}

- (void)buildMenu {
    NSMenu *main = [[NSMenu alloc] init];
    NSMenuItem *appItem = [[NSMenuItem alloc] init];
    [main addItem:appItem];
    NSMenu *appMenu = [[NSMenu alloc] initWithTitle:@"DeepCleanGent"];
    [appMenu addItemWithTitle:@"关于 DeepCleanGent"
                       action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItemWithTitle:@"退出 DeepCleanGent"
                       action:@selector(terminate:) keyEquivalent:@"q"];
    appItem.submenu = appMenu;

    NSMenuItem *editItem = [[NSMenuItem alloc] init];
    [main addItem:editItem];
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"编辑"];
    [editMenu addItemWithTitle:@"全选" action:@selector(selectAll:) keyEquivalent:@"a"];
    [editMenu addItemWithTitle:@"复制" action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:@"粘贴" action:@selector(paste:) keyEquivalent:@"v"];
    editItem.submenu = editMenu;
    [NSApp setMainMenu:main];
}

- (void)createWindow {
    NSRect frame = NSMakeRect(0, 0, 1180, 780);
    NSWindowStyleMask mask = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                             NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable;
    self.window = [[NSWindow alloc] initWithContentRect:frame styleMask:mask
                                                backing:NSBackingStoreBuffered defer:NO];
    [self.window setTitle:@"DeepCleanGent"];
    [self.window setMinSize:NSMakeSize(960, 640)];
    [self.window setBackgroundColor:[NSColor colorWithRed:0.05 green:0.06 blue:0.09 alpha:1.0]];
    [self.window center];
    self.window.delegate = self;

    WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
    self.webView = [[WKWebView alloc] initWithFrame:frame configuration:config];
    self.webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [self.window.contentView addSubview:self.webView];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)startServer {
    NSString *resources = [[NSBundle mainBundle] resourcePath];
    NSString *script = [resources stringByAppendingPathComponent:@"app/server.py"];
    if (![[NSFileManager defaultManager] fileExistsAtPath:script]) {
        [self showError:@"找不到本地服务脚本：\n" detail:script];
        return;
    }
    self.portFile = [NSTemporaryDirectory()
        stringByAppendingPathComponent:[NSString stringWithFormat:@"deepcleangent-%d.port", getpid()]];
    [[NSFileManager defaultManager] removeItemAtPath:self.portFile error:NULL];

    NSTask *task = [[NSTask alloc] init];
#if defined(__arm64__)
    NSString *embeddedPython = [resources stringByAppendingPathComponent:@"python-arm64/bin/python3"];
#else
    NSString *embeddedPython = [resources stringByAppendingPathComponent:@"python-x64/bin/python3"];
#endif
    if ([[NSFileManager defaultManager] isExecutableFileAtPath:embeddedPython]) {
        task.launchPath = embeddedPython;
    } else {
        task.launchPath = @"/usr/bin/python3";
    }
    task.arguments = @[script, @"--port", @"0", @"--port-file", self.portFile];
    NSString *logPath = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/DeepCleanGent.log"];
    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm fileExistsAtPath:logPath]) [fm createFileAtPath:logPath contents:nil attributes:nil];
    NSFileHandle *fh = [NSFileHandle fileHandleForWritingAtPath:logPath];
    [fh seekToEndOfFile];
    task.standardOutput = fh;
    task.standardError = fh;
    @try {
        [task launch];
    } @catch (NSException *ex) {
        [self showError:@"启动本地服务失败" detail:ex.reason ?: @"未知错误"];
        return;
    }
    self.serverTask = task;
    [self waitForPort:0];
}

- (void)waitForPort:(NSInteger)attempt {
    NSString *text = nil;
    if ([[NSFileManager defaultManager] fileExistsAtPath:self.portFile]) {
        text = [NSString stringWithContentsOfFile:self.portFile encoding:NSUTF8StringEncoding error:NULL];
        text = [text stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    }
    if (text.length > 0) {
        NSURL *url = [NSURL URLWithString:[NSString stringWithFormat:@"http://127.0.0.1:%@/", text]];
        [self.webView loadRequest:[NSURLRequest requestWithURL:url]];
        return;
    }
    if (!self.serverTask || !self.serverTask.isRunning || attempt > 60) {
        [self showError:@"本地服务没有启动"
                  detail:@"请查看 ~/Library/Logs/DeepCleanGent.log。若系统未安装 Python 3，可重新下载完整安装包（应用内已打包独立 Python 运行时）。"];
        return;
    }
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.25 * NSEC_PER_SEC)),
                   dispatch_get_main_queue(), ^{ [self waitForPort:attempt + 1]; });
}

- (void)showError:(NSString *)message detail:(NSString *)detail {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = message ?: @"DeepCleanGent";
    alert.informativeText = detail ?: @"";
    [alert addButtonWithTitle:@"好"];
    [alert runModal];
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    if (self.serverTask && self.serverTask.isRunning) {
        [self.serverTask terminate];
    }
    [[NSFileManager defaultManager] removeItemAtPath:self.portFile error:NULL];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender {
    return YES;
}

@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        AppDelegate *delegate = [[AppDelegate alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
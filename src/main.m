#import <AppKit/AppKit.h>

static NSString *const AppTitle = @"Codex Continue After Reset";

static BOOL Armed(NSDictionary *job) {
    return [@[@"armed", @"waiting", @"sending", @"running"] containsObject:job[@"status"] ?: @""];
}
static BOOL Sending(NSDictionary *job) {
    return [@[@"sending", @"running"] containsObject:job[@"status"] ?: @""];
}

@interface Picker : NSObject <NSApplicationDelegate, NSTableViewDataSource, NSTableViewDelegate, NSSearchFieldDelegate>
@property NSWindow *window;
@property NSTableView *table;
@property NSSearchField *search;
@property NSButton *refresh;
@property NSButton *openChat;
@property NSTextField *usage;
@property NSTextField *status;
@property NSArray<NSDictionary *> *chats;
@property NSDictionary<NSString *, NSDictionary *> *jobs;
@property NSArray<NSDictionary *> *rows;
@property NSMutableSet<NSString *> *pending;
@property NSTimer *searchTimer;
@property BOOL loading;
@end

@implementation Picker

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.chats = @[];
    self.jobs = @{};
    self.rows = @[];
    self.pending = [NSMutableSet set];
    [self makeMenu];
    [self makeWindow];
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [self refreshChats:nil];
    [NSTimer scheduledTimerWithTimeInterval:5 repeats:YES block:^(NSTimer *timer) {
        [self readState];
    }];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender { return YES; }

- (void)makeMenu {
    NSMenu *main = [[NSMenu alloc] init];
    NSMenuItem *entry = [[NSMenuItem alloc] init];
    NSMenu *app = [[NSMenu alloc] initWithTitle:AppTitle];
    [app addItemWithTitle:[@"Quit " stringByAppendingString:AppTitle] action:@selector(terminate:) keyEquivalent:@"q"];
    entry.submenu = app;
    [main addItem:entry];
    NSMenuItem *editing = [[NSMenuItem alloc] init];
    NSMenu *edit = [[NSMenu alloc] initWithTitle:@"Edit"];
    [edit addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
    [edit addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
    [edit addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
    [edit addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
    editing.submenu = edit;
    [main addItem:editing];
    NSApp.mainMenu = main;
}

- (void)makeWindow {
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 890, 540)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = AppTitle;
    self.window.minSize = NSMakeSize(665, 410);
    NSTextField *title = [NSTextField labelWithString:AppTitle];
    title.font = [NSFont systemFontOfSize:26 weight:NSFontWeightSemibold];
    NSTextField *description = [NSTextField wrappingLabelWithString:
        @"Check a running chat or one stopped by a usage limit. The background helper resumes it when its Codex allowance returns."];
    description.textColor = NSColor.secondaryLabelColor;
    self.usage = [NSTextField labelWithString:@"Reading Codex usage…"];
    self.usage.font = [NSFont monospacedDigitSystemFontOfSize:13 weight:NSFontWeightMedium];
    self.usage.lineBreakMode = NSLineBreakByTruncatingTail;
    self.search = [[NSSearchField alloc] init];
    self.search.placeholderString = @"Search local chat titles";
    self.search.delegate = self;
    self.refresh = [NSButton buttonWithTitle:@"Refresh" target:self action:@selector(refreshChats:)];
    self.openChat = [NSButton buttonWithTitle:@"Open in Codex" target:self action:@selector(openSelectedChat:)];
    self.openChat.enabled = NO;
    NSStackView *controls = [NSStackView stackViewWithViews:@[self.search, self.refresh, self.openChat]];
    controls.spacing = 8;
    [self.search setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];

    NSScrollView *scroll = [[NSScrollView alloc] init];
    scroll.hasVerticalScroller = YES;
    scroll.borderType = NSBezelBorder;
    self.table = [[NSTableView alloc] init];
    self.table.style = NSTableViewStyleInset;
    self.table.usesAlternatingRowBackgroundColors = YES;
    self.table.rowHeight = 40;
    self.table.dataSource = self;
    self.table.delegate = self;
    self.table.target = self;
    self.table.doubleAction = @selector(openSelectedChat:);
    self.table.columnAutoresizingStyle = NSTableViewLastColumnOnlyAutoresizingStyle;
    NSArray *columns = @[@[@"check", @"Resume", @72, @72], @[@"title", @"Chat", @390, @220], @[@"status", @"Status", @360, @220]];
    for (NSArray *values in columns) {
        NSTableColumn *column = [[NSTableColumn alloc] initWithIdentifier:values[0]];
        column.title = values[1];
        column.width = [values[2] doubleValue];
        column.minWidth = [values[3] doubleValue];
        if ([values[0] isEqualToString:@"check"]) column.resizingMask = NSTableColumnNoResizing;
        [self.table addTableColumn:column];
    }
    scroll.documentView = self.table;
    self.status = [NSTextField labelWithString:@""];
    self.status.textColor = NSColor.secondaryLabelColor;
    self.status.lineBreakMode = NSLineBreakByTruncatingTail;
    NSStackView *stack = [NSStackView stackViewWithViews:@[title, description, self.usage, controls, scroll, self.status]];
    stack.orientation = NSUserInterfaceLayoutOrientationVertical;
    stack.alignment = NSLayoutAttributeLeading;
    stack.spacing = 10;
    [stack setCustomSpacing:5 afterView:title];
    [stack setCustomSpacing:15 afterView:self.usage];
    stack.translatesAutoresizingMaskIntoConstraints = NO;
    NSView *container = self.window.contentView;
    [container addSubview:stack];
    [NSLayoutConstraint activateConstraints:@[
        [stack.leadingAnchor constraintEqualToAnchor:container.leadingAnchor constant:22],
        [stack.trailingAnchor constraintEqualToAnchor:container.trailingAnchor constant:-22],
        [stack.topAnchor constraintEqualToAnchor:container.topAnchor constant:18],
        [stack.bottomAnchor constraintEqualToAnchor:container.bottomAnchor constant:-15],
    ]];
    for (NSView *view in @[description, self.usage, controls, scroll, self.status]) {
        [view.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
    }
}

- (void)run:(NSArray<NSString *> *)args completion:(void (^)(NSDictionary *))completion {
    NSURL *script = [NSBundle.mainBundle URLForResource:@"resume" withExtension:@"py"];
    NSString *python = [NSBundle.mainBundle objectForInfoDictionaryKey:@"ResumePythonExecutable"];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSTask *task = [[NSTask alloc] init];
        NSPipe *pipe = [NSPipe pipe];
        task.executableURL = [NSURL fileURLWithPath:python];
        task.arguments = [@[@"-I", @"-B", script.path] arrayByAddingObjectsFromArray:args];
        task.standardOutput = pipe;
        task.standardError = NSFileHandle.fileHandleWithNullDevice;
        NSDictionary *reply;
        if ([task launchAndReturnError:nil]) {
            NSData *data = [pipe.fileHandleForReading readDataToEndOfFile];
            [task waitUntilExit];
            if (task.terminationStatus == 0) {
                id value = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                if ([value isKindOfClass:NSDictionary.class]) reply = value;
            }
        }
        NSDictionary *result = reply ?: @{@"error": @"Could not connect to Codex. Try Refresh."};
        dispatch_async(dispatch_get_main_queue(), ^{ completion(result); });
    });
}

- (void)controlTextDidChange:(NSNotification *)notification {
    [self.searchTimer invalidate];
    self.searchTimer = [NSTimer scheduledTimerWithTimeInterval:0.45 repeats:NO block:^(NSTimer *timer) {
        [self refreshChats:nil];
    }];
}

- (void)refreshChats:(id)sender {
    if (self.loading) return;
    self.loading = YES;
    self.refresh.enabled = NO;
    self.status.stringValue = @"Reading local chats…";
    NSString *query = self.search.stringValue;
    [self run:@[@"snapshot", query] completion:^(NSDictionary *result) {
        self.loading = NO;
        self.refresh.enabled = YES;
        if (result[@"error"]) {
            self.usage.stringValue = @"Codex usage unavailable";
            self.status.stringValue = result[@"error"];
        } else {
            self.chats = result[@"chats"];
            NSMutableDictionary *jobs = [NSMutableDictionary dictionary];
            for (NSDictionary *job in result[@"jobs"]) jobs[job[@"id"]] = job;
            self.jobs = jobs;
            NSMutableArray *windows = [NSMutableArray array];
            NSDateFormatter *date = [[NSDateFormatter alloc] init];
            date.dateStyle = NSDateFormatterShortStyle;
            date.timeStyle = NSDateFormatterShortStyle;
            for (NSDictionary *window in result[@"windows"]) {
                NSNumber *duration = window[@"windowDurationMins"];
                NSInteger minutes = [duration isKindOfClass:NSNumber.class] ? duration.integerValue : 0;
                NSString *name = minutes == 300 ? @"5-hour" : minutes == 10080 ? @"Weekly" : @"Codex";
                NSInteger remaining = MAX(0, 100 - [window[@"usedPercent"] integerValue]);
                NSString *line = [NSString stringWithFormat:@"%@ allowance  %ld%% left", name, (long)remaining];
                NSNumber *reset = window[@"resetsAt"];
                if ([reset isKindOfClass:NSNumber.class] && reset.doubleValue > NSDate.date.timeIntervalSince1970) {
                    line = [line stringByAppendingFormat:@" · resets %@",
                        [date stringFromDate:[NSDate dateWithTimeIntervalSince1970:reset.doubleValue]]];
                }
                [windows addObject:line];
            }
            self.usage.stringValue = windows.count ? [windows componentsJoinedByString:@"     |     "] : @"Codex usage unavailable";
            [self render:result[@"health"]];
        }
        if (![query isEqualToString:self.search.stringValue]) [self refreshChats:nil];
    }];
}

- (void)readState {
    if (self.loading || self.pending.count) return;
    [self run:@[@"local-state"] completion:^(NSDictionary *result) {
        if (!self.loading && !self.pending.count && result[@"jobs"] && ![self.jobs isEqual:result[@"jobs"]]) {
            self.jobs = result[@"jobs"];
            [self render:result[@"health"]];
        }
    }];
}

- (NSDictionary *)selectedRow {
    NSInteger index = self.table.selectedRow;
    return index >= 0 && index < self.rows.count ? self.rows[index] : nil;
}

- (void)render:(NSString *)health {
    NSString *selected = [self selectedRow][@"id"];
    NSMutableArray *armed = [NSMutableArray array];
    NSMutableArray *eligible = [NSMutableArray array];
    NSMutableArray *other = [NSMutableArray array];
    NSMutableSet *seen = [NSMutableSet set];
    for (NSDictionary *chat in self.chats) {
        NSString *identifier = chat[@"id"];
        NSDictionary *job = self.jobs[identifier];
        [seen addObject:identifier];
        NSMutableArray *group = Armed(job) ? armed : [chat[@"eligible"] boolValue] ? eligible : other;
        [group addObject:chat];
    }
    for (NSDictionary *job in self.jobs.allValues) {
        if (![seen containsObject:job[@"id"]]) {
            NSMutableArray *group = Armed(job) ? armed : other;
            [group addObject:job];
        }
    }
    self.rows = [[armed arrayByAddingObjectsFromArray:eligible] arrayByAddingObjectsFromArray:other];
    [self.table reloadData];
    NSUInteger index = [self.rows indexOfObjectPassingTest:^BOOL(NSDictionary *row, NSUInteger idx, BOOL *stop) {
        return [row[@"id"] isEqualToString:selected];
    }];
    if (index != NSNotFound) [self.table selectRowIndexes:[NSIndexSet indexSetWithIndex:index] byExtendingSelection:NO];
    self.openChat.enabled = [self selectedRow] != nil;
    if (health.length) self.status.stringValue = health;
    else if (armed.count) self.status.stringValue = [NSString stringWithFormat:
        @"%lu selected · Background checks run while you’re logged in and this Mac is awake.", (unsigned long)armed.count];
    else if (eligible.count) self.status.stringValue = @"Select the chats you want to resume automatically.";
    else self.status.stringValue = @"No running or quota-stopped chats in this list. Refresh after Codex reaches a limit.";
}

- (NSInteger)numberOfRowsInTableView:(NSTableView *)tableView { return self.rows.count; }

- (NSView *)tableView:(NSTableView *)tableView viewForTableColumn:(NSTableColumn *)column row:(NSInteger)index {
    NSDictionary *row = self.rows[index];
    NSDictionary *job = self.jobs[row[@"id"]];
    NSView *cell = [[NSView alloc] init];
    if ([column.identifier isEqualToString:@"check"]) {
        NSButton *button = [NSButton checkboxWithTitle:@"" target:self action:@selector(toggle:)];
        button.identifier = row[@"id"];
        button.state = Armed(job) ? NSControlStateValueOn : NSControlStateValueOff;
        button.enabled = (Armed(job) || [row[@"eligible"] boolValue]) && !Sending(job) && ![self.pending containsObject:row[@"id"]];
        button.accessibilityLabel = [@"Resume " stringByAppendingString:row[@"title"]];
        button.translatesAutoresizingMaskIntoConstraints = NO;
        [cell addSubview:button];
        [NSLayoutConstraint activateConstraints:@[
            [button.centerXAnchor constraintEqualToAnchor:cell.centerXAnchor],
            [button.centerYAnchor constraintEqualToAnchor:cell.centerYAnchor],
        ]];
    } else {
        BOOL title = [column.identifier isEqualToString:@"title"];
        NSString *text = title ? row[@"title"] : job[@"detail"] ?: row[@"status"];
        NSTextField *label = [NSTextField labelWithString:text ?: @""];
        label.lineBreakMode = NSLineBreakByTruncatingTail;
        label.font = [NSFont systemFontOfSize:13 weight:title ? NSFontWeightMedium : NSFontWeightRegular];
        if (!title) label.textColor = [job[@"status"] isEqualToString:@"attention"] ? NSColor.systemOrangeColor : NSColor.secondaryLabelColor;
        cell.toolTip = title ? row[@"cwd"] : text;
        label.translatesAutoresizingMaskIntoConstraints = NO;
        [cell addSubview:label];
        [NSLayoutConstraint activateConstraints:@[
            [label.leadingAnchor constraintEqualToAnchor:cell.leadingAnchor constant:4],
            [label.trailingAnchor constraintEqualToAnchor:cell.trailingAnchor constant:-5],
            [label.centerYAnchor constraintEqualToAnchor:cell.centerYAnchor],
        ]];
    }
    return cell;
}

- (void)tableViewSelectionDidChange:(NSNotification *)notification { self.openChat.enabled = [self selectedRow] != nil; }

- (void)toggle:(NSButton *)sender {
    NSString *identifier = sender.identifier;
    if (!identifier || [self.pending containsObject:identifier]) return;
    NSString *action = Armed(self.jobs[identifier]) ? @"disarm" : @"arm";
    [self.pending addObject:identifier];
    sender.enabled = NO;
    [self run:@[action, identifier] completion:^(NSDictionary *result) {
        [self.pending removeObject:identifier];
        if (result[@"error"]) {
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = @"Could not update this selection";
            alert.informativeText = result[@"error"];
            [alert beginSheetModalForWindow:self.window completionHandler:nil];
        }
        [self.table reloadData];
        [self readState];
    }];
}

- (void)openSelectedChat:(id)sender {
    NSString *identifier = [self selectedRow][@"id"];
    if (!identifier || ![[NSUUID alloc] initWithUUIDString:identifier]) return;
    NSURL *url = [NSURL URLWithString:[@"codex://threads/" stringByAppendingString:identifier]];
    [NSWorkspace.sharedWorkspace openURL:url];
}
@end

int main(void) {
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        Picker *picker = [[Picker alloc] init];
        app.delegate = picker;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        [app run];
        return 0;
    }
}

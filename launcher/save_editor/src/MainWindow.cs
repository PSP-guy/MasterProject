using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace BD2SaveEditor
{
    internal delegate object ApiAction(AdminApi api);
    internal delegate string SnapshotVerifier(GameSnapshot snapshot, object result);
    internal delegate void WriteSuccessHandler(object result, GameSnapshot snapshot, string backupId);

    internal sealed class SessionLoadResult
    {
        public AdminApi Api;
        public List<UserView> Users = new List<UserView>();
        public UserView Target;
        public GameSnapshot Snapshot;
        public bool TargetFromSaved;
    }

    /// <summary>
    /// 独立 WPF 存档修改器（C# 5 / .NET Framework 4.x / 零第三方依赖）。
    ///
    /// 安全模型：
    /// * 只通过本机 Admin HTTP API 操作；先登录管理员，再解析目标玩家（支持多 auth_user）。
    /// * 目标玩家选择：优先记住的选择；否则唯一玩家自动选中；无玩家则管理员自己；
    ///   多个玩家必须显式选择（默认不加载/不修改管理员自己的存档）。
    /// * 每次写操作前自动创建服务端 baseline 快照（含数据库）并读回确认，失败即中止；
    ///   写入后重新拉取 /admin/slots + /admin/summary + /admin/state 并断言结果。
    /// * 所有写操作必须二次确认；不保存明文密码，仅 DPAPI 加密保存会话 Cookie。
    /// * 服务端未运行时有明确的启动指引，不静默失败。
    /// </summary>
    public sealed class MainWindow : Window
    {
        private const int MaxCurrency = 2000000000;
        private const int MaxLevel = 9999;
        private const int MaxItemType = 999;
        private const int MaxItemId = 99999999;
        private const int MaxItemCount = 1000000;
        private const int MaxItemStack = 1000000;
        private const int MaxSlotName = 64;

        private readonly string _initialUrl;
        private AppSettings _settings = new AppSettings();
        private AdminApi _api;
        private List<UserView> _users = new List<UserView>();
        private UserView _selectedUser;
        private GameSnapshot _snapshot;
        private SlotView _selectedSlot;
        private int _selectedSlotId;
        private bool _connected;
        private bool _busy;
        private bool _suppressUserChange;
        private bool _suppressSlotChange;
        private string _noticeTitle = "未连接服务端";
        private string _noticeBody = "";

        // 顶部 / 连接区
        private TextBlock _pillText;
        private Border _pillWrap;
        private TextBox _txtUrl;
        private TextBox _txtUser;
        private PasswordBox _pwd;
        private CheckBox _chkRemember;
        private Button _btnConnect;

        // 目标玩家栏
        private Border _targetBar;
        private ComboBox _cmbTargetUser;
        private TextBlock _lblTargetInfo;
        private Button _btnRefresh;

        // 主体
        private Border _noticeCard;
        private TextBlock _lblNoticeTitle;
        private TextBlock _lblNotice;
        private Grid _mainGrid;
        private ListBox _slotList;
        private TextBlock _lblSlotDetail;
        private TextBox _txtRename;
        private Button _btnRename;
        private Button _btnSwitch;
        private Button _btnProtect;

        // 编辑表单
        private TextBlock _lblEditTarget;
        private TextBlock _lblEditHint;
        private TextBox _txtGold;
        private TextBox _txtFree;
        private TextBox _txtJewelry;
        private TextBox _txtCatalyst;
        private TextBox _txtMileage;
        private Button _btnSetCurrency;
        private TextBox _txtLevel;
        private Button _btnSetLevel;
        private TextBox _txtItemType;
        private TextBox _txtItemId;
        private TextBox _txtItemCount;
        private Button _btnGrant;
        private Button _btnUnlockAll;

        // 日志 / 状态
        private TextBox _txtLog;
        private TextBlock _lblStatus;

        public MainWindow(string initialUrl)
        {
            _initialUrl = initialUrl ?? "";
            Title = "棕色尘埃2 · 存档修改器";
            Width = 1200;
            Height = 860;
            MinWidth = 1040;
            MinHeight = 720;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            Background = Palette.BgWindow;
            Foreground = Palette.TextMain;
            FontFamily = UiFont();
            UseLayoutRounding = true;

            try
            {
                string ico = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "client", "assets", "private.ico");
                if (File.Exists(ico)) Icon = BitmapFrame.Create(new Uri(ico, UriKind.Absolute));
            }
            catch { }

            BuildUi();
            LoadSettings();

            Loaded += delegate
            {
                Log("存档修改器已就绪 (v" + AppInfo.Version + ")。写入前自动 baseline 备份 + 二次确认 + 读回校验。");
                UpdateControlStates();
                // 启动时尝试自动连接（优先使用记住的会话；失败只显示指引，不弹窗打扰）。
                Dispatcher.BeginInvoke(new Action(delegate { ConnectAsync(); }));
            };
        }

        private static FontFamily UiFont()
        {
            return new FontFamily("Microsoft YaHei UI, Microsoft YaHei, Segoe UI");
        }

        private void LoadSettings()
        {
            _settings = AppSettings.Load();
            _txtUrl.Text = string.IsNullOrEmpty(_initialUrl) ? _settings.Url : _initialUrl;
            _txtUser.Text = _settings.Username;
            _chkRemember.IsChecked = _settings.Remember;
            _pwd.Password = "";
            _noticeTitle = "未连接服务端";
            _noticeBody = "请先启动本地自建服，然后输入管理员账号与密码并点击「连接并登录」。\n\n"
                + "启动方式：\n"
                + "1) 打开 BD2Launcher.exe，点击「打开自建服客户端」；或\n"
                + "2) 在项目根目录运行：powershell -NoProfile -ExecutionPolicy Bypass -File server\\server_ctrl.ps1 -Action start\n\n"
                + "默认服务端地址：" + "http://127.0.0.1:8899" + "。\n"
                + "默认管理员用户名 admin，密码见 server\\config\\server.json 的 auth.default_admin_password；首次登录后建议修改。";
        }

        // ==================================================================
        // UI 构建
        // ==================================================================
        private static Border NewCard(Thickness margin, Thickness padding)
        {
            Border b = new Border();
            b.Background = Palette.BgCard;
            b.BorderBrush = Palette.BorderSub;
            b.BorderThickness = new Thickness(1);
            b.CornerRadius = new CornerRadius(10);
            b.Padding = padding;
            b.Margin = margin;
            return b;
        }

        private static Border NewCard(Thickness margin)
        {
            return NewCard(margin, new Thickness(14, 12, 14, 12));
        }

        private static TextBox MakeInput()
        {
            TextBox t = new TextBox();
            t.Height = 32;
            t.Padding = new Thickness(8, 4, 8, 4);
            t.Background = Palette.BgLog;
            t.Foreground = Palette.TextMain;
            t.BorderBrush = Palette.BorderSub;
            t.BorderThickness = new Thickness(1);
            t.CaretBrush = Palette.TextMain;
            t.FontSize = 12.5;
            t.VerticalContentAlignment = VerticalAlignment.Center;
            return t;
        }

        private static TextBlock MakeFieldLabel(string text)
        {
            return new TextBlock { Text = text, FontSize = 11.5, Foreground = Palette.TextMuted, Margin = new Thickness(0, 0, 0, 4) };
        }

        private Button MakeBtn(string text, string autoId, SolidColorBrush bg, SolidColorBrush border, bool bold)
        {
            Button btn = new Button();
            if (!string.IsNullOrEmpty(autoId)) AutomationProperties.SetAutomationId(btn, autoId);
            btn.Content = text;
            btn.Background = bg;
            btn.Foreground = Palette.TextMain;
            btn.BorderBrush = border;
            btn.BorderThickness = new Thickness(1);
            btn.Padding = new Thickness(14, 7, 14, 7);
            btn.FontSize = 12.5;
            btn.FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal;
            btn.Cursor = Cursors.Hand;
            btn.VerticalAlignment = VerticalAlignment.Center;

            ControlTemplate tpl = new ControlTemplate(typeof(Button));
            FrameworkElementFactory bd = new FrameworkElementFactory(typeof(Border), "BtnBd");
            bd.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
            bd.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(Button.BorderBrushProperty));
            bd.SetValue(Border.BorderThicknessProperty, new Thickness(1));
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(7));
            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.MarginProperty, new TemplateBindingExtension(Button.PaddingProperty));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            bd.AppendChild(cp);
            tpl.VisualTree = bd;

            Trigger hover = new Trigger { Property = Button.IsMouseOverProperty, Value = true };
            hover.Setters.Add(new Setter(Border.BorderBrushProperty, Palette.Sky, "BtnBd"));
            tpl.Triggers.Add(hover);

            Trigger disabled = new Trigger { Property = Button.IsEnabledProperty, Value = false };
            disabled.Setters.Add(new Setter(UIElement.OpacityProperty, 0.5));
            tpl.Triggers.Add(disabled);
            btn.Template = tpl;
            return btn;
        }

        private Button MakePrimaryBtn(string text, string autoId)
        {
            return MakeBtn(text, autoId, Palette.EmeraldDark, Palette.Emerald, true);
        }

        private Button MakeSlateBtn(string text, string autoId)
        {
            return MakeBtn(text, autoId, Palette.SlateBtn, Palette.BorderSub, false);
        }

        private Button MakeAmberBtn(string text, string autoId)
        {
            return MakeBtn(text, autoId, Palette.AmberDark, Palette.Amber, true);
        }

        private static StackPanel MakeSectionHeader(string title, string subtitle, SolidColorBrush accent)
        {
            StackPanel sp = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 10) };
            Border stripe = new Border { Width = 4, Height = 16, CornerRadius = new CornerRadius(2), Background = accent, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            sp.Children.Add(stripe);
            TextBlock t = new TextBlock { Text = title, FontSize = 13.5, FontWeight = FontWeights.Bold, Foreground = Palette.TextMain, VerticalAlignment = VerticalAlignment.Center };
            sp.Children.Add(t);
            if (!string.IsNullOrEmpty(subtitle))
            {
                TextBlock s = new TextBlock { Text = "  " + subtitle, FontSize = 11.5, Foreground = Palette.TextMuted, VerticalAlignment = VerticalAlignment.Center };
                sp.Children.Add(s);
            }
            return sp;
        }

        private Border MakeSectionCard(string title, string subtitle, SolidColorBrush accent, UIElement content, Thickness margin)
        {
            StackPanel sp = new StackPanel();
            sp.Children.Add(MakeSectionHeader(title, subtitle, accent));
            sp.Children.Add(content);
            Border card = NewCard(margin);
            card.Child = sp;
            return card;
        }

        private static StackPanel MakeField(string label, FrameworkElement control, double rightMargin)
        {
            StackPanel f = new StackPanel { Margin = new Thickness(0, 0, rightMargin, 0) };
            f.Children.Add(MakeFieldLabel(label));
            f.Children.Add(control);
            return f;
        }

        private void BuildUi()
        {
            Grid root = new Grid();
            root.Margin = new Thickness(20, 16, 20, 12);
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });                 // 0 header
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });                 // 1 connection
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });                 // 2 target bar
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // 3 body
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });                 // 4 log
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });                 // 5 status
            Content = root;

            // ---------- 0) Header ----------
            Grid header = new Grid();
            header.Margin = new Thickness(0, 0, 0, 12);
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel brand = new StackPanel();
            TextBlock title = new TextBlock { Text = "棕色尘埃2 · 存档修改器", FontSize = 22, FontWeight = FontWeights.Bold, Foreground = Palette.TextMain };
            TextBlock sub = new TextBlock { Text = "本地私服安全编辑 · 写入前自动快照 · 二次确认 · 读回校验 · 独立 WPF 版 v" + AppInfo.Version, FontSize = 12, Foreground = Palette.TextMuted, Margin = new Thickness(0, 3, 0, 0) };
            brand.Children.Add(title);
            brand.Children.Add(sub);
            Grid.SetColumn(brand, 0);
            header.Children.Add(brand);

            _pillWrap = new Border();
            _pillWrap.Background = Palette.BgCardInner;
            _pillWrap.BorderBrush = Palette.BorderSub;
            _pillWrap.BorderThickness = new Thickness(1);
            _pillWrap.CornerRadius = new CornerRadius(12);
            _pillWrap.Padding = new Thickness(12, 5, 12, 5);
            _pillWrap.VerticalAlignment = VerticalAlignment.Center;
            _pillText = new TextBlock { Text = "未连接", FontSize = 11.5, FontWeight = FontWeights.SemiBold, Foreground = Palette.TextMuted };
            _pillWrap.Child = _pillText;
            Grid.SetColumn(_pillWrap, 1);
            header.Children.Add(_pillWrap);
            Grid.SetRow(header, 0);
            root.Children.Add(header);

            // ---------- 1) Connection card ----------
            Border connCard = NewCard(new Thickness(0, 0, 0, 10));
            StackPanel connOuter = new StackPanel();
            Grid connGrid = new Grid();
            connGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            connGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(140) });
            connGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
            connGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            connGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            _txtUrl = MakeInput();
            AutomationProperties.SetAutomationId(_txtUrl, "TxtServerUrl");
            _txtUrl.ToolTip = "服务端基础地址，默认 http://127.0.0.1:8899（通过 BD2Launcher.exe 启动）";
            StackPanel fUrl = MakeField("服务端地址", _txtUrl, 10);
            Grid.SetColumn(fUrl, 0);
            connGrid.Children.Add(fUrl);

            _txtUser = MakeInput();
            AutomationProperties.SetAutomationId(_txtUser, "TxtAdminUser");
            StackPanel fUser = MakeField("管理员账号", _txtUser, 10);
            Grid.SetColumn(fUser, 1);
            connGrid.Children.Add(fUser);

            _pwd = new PasswordBox();
            _pwd.Height = 32;
            _pwd.Padding = new Thickness(8, 4, 8, 4);
            _pwd.Background = Palette.BgLog;
            _pwd.Foreground = Palette.TextMain;
            _pwd.BorderBrush = Palette.BorderSub;
            _pwd.BorderThickness = new Thickness(1);
            _pwd.FontSize = 12.5;
            AutomationProperties.SetAutomationId(_pwd, "TxtAdminPassword");
            _pwd.KeyDown += delegate(object s, KeyEventArgs ke)
            {
                if (ke.Key == Key.Enter) { ke.Handled = true; if (!_connected) ConnectAsync(); }
            };
            StackPanel fPwd = MakeField("管理员密码", _pwd, 12);
            Grid.SetColumn(fPwd, 2);
            connGrid.Children.Add(fPwd);

            _chkRemember = new CheckBox();
            _chkRemember.Content = "记住会话";
            _chkRemember.Foreground = Palette.TextMain;
            _chkRemember.FontSize = 12;
            _chkRemember.VerticalAlignment = VerticalAlignment.Bottom;
            _chkRemember.Margin = new Thickness(0, 0, 12, 5);
            _chkRemember.ToolTip = "仅用 Windows DPAPI 加密保存会话 Cookie（%APPDATA%\\BD2SaveEditor），不保存密码";
            AutomationProperties.SetAutomationId(_chkRemember, "ChkRememberSession");
            _chkRemember.Checked += delegate { OnRememberChanged(); };
            _chkRemember.Unchecked += delegate { OnRememberChanged(); };
            Grid.SetColumn(_chkRemember, 3);
            connGrid.Children.Add(_chkRemember);

            _btnConnect = MakePrimaryBtn("连接并登录", "BtnConnect");
            _btnConnect.MinWidth = 112;
            _btnConnect.Margin = new Thickness(0, 18, 0, 0);
            _btnConnect.Click += delegate { OnConnectClicked(); };
            Grid.SetColumn(_btnConnect, 4);
            connGrid.Children.Add(_btnConnect);

            connOuter.Children.Add(connGrid);
            TextBlock connHint = new TextBlock
            {
                Text = "服务端需已通过 BD2Launcher.exe 或 server\\server_ctrl.ps1 启动；默认密码见 server\\config\\server.json 的 auth.default_admin_password（首次登录后建议修改）。密码不落盘，勾选「记住会话」时仅加密保存会话 Cookie。",
                FontSize = 11,
                Foreground = Palette.TextDim,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 8, 0, 0)
            };
            connOuter.Children.Add(connHint);
            connCard.Child = connOuter;
            Grid.SetRow(connCard, 1);
            root.Children.Add(connCard);

            // ---------- 2) Target user bar ----------
            _targetBar = NewCard(new Thickness(0, 0, 0, 10), new Thickness(12, 8, 12, 8));
            Grid tb = new Grid();
            tb.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            tb.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(400) });
            tb.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            tb.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            TextBlock lblTarget = new TextBlock { Text = "目标玩家", FontSize = 12.5, FontWeight = FontWeights.SemiBold, Foreground = Palette.TextMain, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 10, 0) };
            Grid.SetColumn(lblTarget, 0);
            tb.Children.Add(lblTarget);

            _cmbTargetUser = new ComboBox();
            _cmbTargetUser.Height = 32;
            _cmbTargetUser.Background = Palette.BgCardInner;
            _cmbTargetUser.Foreground = Palette.TextMain;
            _cmbTargetUser.BorderBrush = Palette.BorderSub;
            _cmbTargetUser.Padding = new Thickness(8, 3, 8, 3);
            _cmbTargetUser.FontSize = 12.5;
            _cmbTargetUser.ToolTip = "选择要修改的 auth 用户。admin + alice 等多用户场景下必须选对目标；默认选中唯一玩家，不会默认改管理员自己的存档。";
            AutomationProperties.SetAutomationId(_cmbTargetUser, "CmbTargetUser");
            _cmbTargetUser.SelectionChanged += delegate { OnTargetUserChanged(); };
            Grid.SetColumn(_cmbTargetUser, 1);
            tb.Children.Add(_cmbTargetUser);

            _lblTargetInfo = new TextBlock { Text = "", FontSize = 11.5, Foreground = Palette.TextMuted, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 8, 0), TextTrimming = TextTrimming.CharacterEllipsis };
            Grid.SetColumn(_lblTargetInfo, 2);
            tb.Children.Add(_lblTargetInfo);

            _btnRefresh = MakeSlateBtn("刷新", "BtnRefresh");
            _btnRefresh.Click += delegate { RefreshAsync(); };
            Grid.SetColumn(_btnRefresh, 3);
            tb.Children.Add(_btnRefresh);
            _targetBar.Child = tb;
            _targetBar.Visibility = Visibility.Collapsed;
            Grid.SetRow(_targetBar, 2);
            root.Children.Add(_targetBar);

            // ---------- 3) Body ----------
            Grid body = new Grid();
            Grid.SetRow(body, 3);

            _noticeCard = NewCard(new Thickness(0, 0, 0, 10), new Thickness(24, 20, 24, 20));
            _noticeCard.VerticalAlignment = VerticalAlignment.Top;
            StackPanel noticeSp = new StackPanel();
            _lblNoticeTitle = new TextBlock { Text = "未连接服务端", FontSize = 17, FontWeight = FontWeights.Bold, Foreground = Palette.TextMain, Margin = new Thickness(0, 0, 0, 8) };
            _lblNotice = new TextBlock { Text = "", FontSize = 12.5, Foreground = Palette.TextMuted, TextWrapping = TextWrapping.Wrap, LineHeight = 21 };
            noticeSp.Children.Add(_lblNoticeTitle);
            noticeSp.Children.Add(_lblNotice);
            _noticeCard.Child = noticeSp;
            body.Children.Add(_noticeCard);

            _mainGrid = new Grid();
            _mainGrid.Visibility = Visibility.Collapsed;
            _mainGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(382) });
            _mainGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            body.Children.Add(_mainGrid);

            // ---------- 3a) Left: slots ----------
            Border leftCard = NewCard(new Thickness(0, 0, 12, 0));
            StackPanel leftSp = new StackPanel();
            leftSp.Children.Add(MakeSectionHeader("存档槽位", "选中后可重命名 / 保护 / 切换；数据编辑只作用于当前激活槽位", Palette.Sky));

            _slotList = new ListBox();
            AutomationProperties.SetAutomationId(_slotList, "ListSlots");
            _slotList.Background = Brushes.Transparent;
            _slotList.BorderBrush = Brushes.Transparent;
            _slotList.BorderThickness = new Thickness(0);
            _slotList.Padding = new Thickness(0);
            _slotList.Height = 292;
            _slotList.SelectionMode = SelectionMode.Single;
            ScrollViewer.SetHorizontalScrollBarVisibility(_slotList, ScrollBarVisibility.Disabled);
            _slotList.ItemContainerStyle = MakeSlotItemStyle();
            _slotList.SelectionChanged += delegate { OnSlotSelectionChanged(); };
            leftSp.Children.Add(_slotList);

            Border detailBox = new Border();
            detailBox.Background = Palette.BgLog;
            detailBox.BorderBrush = Palette.BorderSub;
            detailBox.BorderThickness = new Thickness(1);
            detailBox.CornerRadius = new CornerRadius(8);
            detailBox.Padding = new Thickness(10, 8, 10, 8);
            detailBox.Margin = new Thickness(0, 10, 0, 10);
            _lblSlotDetail = new TextBlock { Text = "请选择一个槽位。", FontSize = 11.5, Foreground = Palette.TextMuted, TextWrapping = TextWrapping.Wrap, LineHeight = 18 };
            detailBox.Child = _lblSlotDetail;
            leftSp.Children.Add(detailBox);

            _txtRename = MakeInput();
            AutomationProperties.SetAutomationId(_txtRename, "TxtSlotName");
            _txtRename.Margin = new Thickness(0, 0, 8, 0);
            _txtRename.ToolTip = "重命名选中的槽位（不是游戏内昵称；游戏 UserId 由服务端账号决定）";
            _txtRename.KeyDown += delegate(object s, KeyEventArgs ke)
            {
                if (ke.Key == Key.Enter) { ke.Handled = true; OnRename(); }
            };
            _btnRename = MakeSlateBtn("重命名选中槽位", "BtnRename");
            _btnRename.Click += delegate { OnRename(); };
            Grid renameRow = new Grid();
            renameRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            renameRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(_txtRename, 0);
            Grid.SetColumn(_btnRename, 1);
            renameRow.Children.Add(_txtRename);
            renameRow.Children.Add(_btnRename);
            leftSp.Children.Add(renameRow);

            StackPanel slotBtns = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 10, 0, 0) };
            _btnSwitch = MakeBtn("切换为当前槽位", "BtnSwitchSlot", Palette.SkyDark, Palette.Sky, true);
            _btnSwitch.Margin = new Thickness(0, 0, 8, 0);
            _btnSwitch.Click += delegate { OnSwitchSlot(); };
            _btnProtect = MakeSlateBtn("开启保护", "BtnProtectSlot");
            _btnProtect.Click += delegate { OnProtectSlot(); };
            slotBtns.Children.Add(_btnSwitch);
            slotBtns.Children.Add(_btnProtect);
            leftSp.Children.Add(slotBtns);

            TextBlock slotHint = new TextBlock
            {
                Text = "提示：在线 API 只能修改目标玩家的当前激活槽位；要编辑另一槽位，先「切换为当前槽位」（切换前同样会自动备份）。切换槽位后请重启游戏客户端使新存档生效。",
                FontSize = 11,
                Foreground = Palette.TextDim,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 10, 0, 0)
            };
            leftSp.Children.Add(slotHint);
            leftCard.Child = leftSp;
            Grid.SetColumn(leftCard, 0);
            _mainGrid.Children.Add(leftCard);

            // ---------- 3b) Right: editor ----------
            ScrollViewer rightScroll = new ScrollViewer();
            rightScroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            rightScroll.HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled;
            rightScroll.Padding = new Thickness(0);
            StackPanel rightSp = new StackPanel();
            rightSp.Margin = new Thickness(0, 0, 4, 0);

            // 编辑目标卡
            _lblEditTarget = new TextBlock { Text = "", FontSize = 12.5, Foreground = Palette.TextMain, TextWrapping = TextWrapping.Wrap, LineHeight = 20 };
            _lblEditHint = new TextBlock { Text = "", FontSize = 11.5, Foreground = Palette.TextMuted, TextWrapping = TextWrapping.Wrap, LineHeight = 18, Margin = new Thickness(0, 8, 0, 0) };
            StackPanel editInfo = new StackPanel();
            editInfo.Children.Add(_lblEditTarget);
            editInfo.Children.Add(_lblEditHint);
            rightSp.Children.Add(MakeSectionCard("数据编辑目标", "表单始终编辑目标玩家的激活槽位", Palette.Emerald, editInfo, new Thickness(0, 0, 0, 10)));

            // 货币卡
            Grid curGrid = new Grid();
            for (int i = 0; i < 5; i++) curGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            curGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            curGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            string[] curLabels = { "金币", "免费钻", "付费钻", "天赋药", "里程" };
            _txtGold = MakeInput(); _txtFree = MakeInput(); _txtJewelry = MakeInput(); _txtCatalyst = MakeInput(); _txtMileage = MakeInput();
            TextBox[] curBoxes = { _txtGold, _txtFree, _txtJewelry, _txtCatalyst, _txtMileage };
            string[] curIds = { "TxtGold", "TxtFreeJewelry", "TxtJewelry", "TxtCatalyst", "TxtMileage" };
            for (int i = 0; i < 5; i++)
            {
                AutomationProperties.SetAutomationId(curBoxes[i], curIds[i]);
                StackPanel f = MakeField(curLabels[i], curBoxes[i], i < 4 ? 8 : 0);
                Grid.SetColumn(f, i);
                curGrid.Children.Add(f);
            }
            StackPanel curBody = new StackPanel();
            curBody.Children.Add(curGrid);
            StackPanel curActions = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 10, 0, 0) };
            _btnSetCurrency = MakePrimaryBtn("设置货币", "BtnSetCurrency");
            _btnSetCurrency.Click += delegate { OnSetCurrency(); };
            curActions.Children.Add(_btnSetCurrency);
            TextBlock curHint = new TextBlock { Text = "未修改的字段保持当前值；范围 0..2,000,000,000。金币/免费钻同时写入 profile 与 player_item，读回校验。", FontSize = 11, Foreground = Palette.TextDim, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 0, 0), TextWrapping = TextWrapping.Wrap };
            curActions.Children.Add(curHint);
            curBody.Children.Add(curActions);
            rightSp.Children.Add(MakeSectionCard("货币", "set_currency", Palette.Emerald, curBody, new Thickness(0, 0, 0, 10)));

            // 等级卡
            StackPanel lvBody = new StackPanel();
            StackPanel lvRow = new StackPanel { Orientation = Orientation.Horizontal };
            _txtLevel = MakeInput();
            _txtLevel.Width = 100;
            AutomationProperties.SetAutomationId(_txtLevel, "TxtLevel");
            StackPanel fLv = MakeField("玩家等级（1..9999）", _txtLevel, 10);
            lvRow.Children.Add(fLv);
            _btnSetLevel = MakePrimaryBtn("设置等级", "BtnSetLevel");
            _btnSetLevel.MinWidth = 100;
            _btnSetLevel.Margin = new Thickness(0, 18, 0, 0);
            _btnSetLevel.Click += delegate { OnSetLevel(); };
            lvRow.Children.Add(_btnSetLevel);
            lvBody.Children.Add(lvRow);
            lvBody.Children.Add(new TextBlock { Text = "与 Admin API 语义一致：写入 level_reward=level、exp=level*1000（UserDBInfo 无 Level 字段，为官方近似）。", FontSize = 11, Foreground = Palette.TextDim, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 8, 0, 0) });
            rightSp.Children.Add(MakeSectionCard("玩家等级", "set_level", Palette.Sky, lvBody, new Thickness(0, 0, 0, 10)));

            // 发放道具卡
            StackPanel grantBody = new StackPanel();
            StackPanel grantRow = new StackPanel { Orientation = Orientation.Horizontal };
            _txtItemType = MakeInput(); _txtItemType.Width = 72; _txtItemType.Text = "8";
            _txtItemId = MakeInput(); _txtItemId.Width = 104; _txtItemId.Text = "1000";
            _txtItemCount = MakeInput(); _txtItemCount.Width = 96; _txtItemCount.Text = "25";
            AutomationProperties.SetAutomationId(_txtItemType, "TxtItemType");
            AutomationProperties.SetAutomationId(_txtItemId, "TxtItemId");
            AutomationProperties.SetAutomationId(_txtItemCount, "TxtItemCount");
            grantRow.Children.Add(MakeField("itemType", _txtItemType, 8));
            grantRow.Children.Add(MakeField("itemId", _txtItemId, 8));
            grantRow.Children.Add(MakeField("count", _txtItemCount, 10));
            _btnGrant = MakePrimaryBtn("发放道具", "BtnGrantItem");
            _btnGrant.MinWidth = 100;
            _btnGrant.Margin = new Thickness(0, 18, 0, 0);
            _btnGrant.Click += delegate { OnGrantItem(); };
            grantRow.Children.Add(_btnGrant);
            grantBody.Children.Add(grantRow);
            grantBody.Children.Add(new TextBlock
            {
                Text = "itemType 示例：3 免费钻 / 4 金币 / 6 角色 / 8 资源 / 10 装备 / 11 服装 / 12 特效药 / 20 里程；货币 itemId 填 0。在线支持全部类型，复杂类型（角色/服装/装备/随机箱等）由服务端领域规则结算。",
                FontSize = 11,
                Foreground = Palette.TextDim,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 8, 0, 0)
            });
            rightSp.Children.Add(MakeSectionCard("发放道具 / 货币", "grant_item", Palette.Violet, grantBody, new Thickness(0, 0, 0, 10)));

            // 全解锁卡
            StackPanel unlockBody = new StackPanel { Orientation = Orientation.Horizontal };
            _btnUnlockAll = MakeAmberBtn("解锁全部卡带", "BtnUnlockAll");
            _btnUnlockAll.MinWidth = 130;
            _btnUnlockAll.Click += delegate { OnUnlockAll(); };
            unlockBody.Children.Add(_btnUnlockAll);
            TextBlock unlockHint = new TextBlock
            {
                Text = "对目标玩家激活槽位调用 /admin/unlock_all：将全部卡带设为已购买并解锁（clear_quest_count=9999）。",
                FontSize = 11,
                Foreground = Palette.TextDim,
                VerticalAlignment = VerticalAlignment.Center,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(10, 0, 0, 0)
            };
            unlockBody.Children.Add(unlockHint);
            rightSp.Children.Add(MakeSectionCard("卡带全解锁", "unlock_all", Palette.Amber, unlockBody, new Thickness(0, 0, 0, 10)));

            rightScroll.Content = rightSp;
            Grid.SetColumn(rightScroll, 1);
            _mainGrid.Children.Add(rightScroll);

            Grid.SetRow(body, 3);
            root.Children.Add(body);

            // ---------- 4) Log ----------
            Border logCard = NewCard(new Thickness(0, 10, 0, 6), new Thickness(12, 8, 12, 10));
            StackPanel logSp = new StackPanel();
            Grid logHead = new Grid();
            logHead.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            logHead.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            TextBlock logTitle = new TextBlock { Text = "操作日志", FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = Palette.TextMain, VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(logTitle, 0);
            logHead.Children.Add(logTitle);
            Button btnClearLog = MakeSlateBtn("清空日志", "BtnClearLog");
            btnClearLog.Padding = new Thickness(9, 3, 9, 3);
            btnClearLog.FontSize = 11;
            btnClearLog.Click += delegate { if (_txtLog != null) _txtLog.Clear(); };
            Grid.SetColumn(btnClearLog, 1);
            logHead.Children.Add(btnClearLog);
            logSp.Children.Add(logHead);
            _txtLog = new TextBox();
            _txtLog.Height = 92;
            _txtLog.Margin = new Thickness(0, 6, 0, 0);
            _txtLog.IsReadOnly = true;
            _txtLog.AcceptsReturn = true;
            _txtLog.TextWrapping = TextWrapping.Wrap;
            _txtLog.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            _txtLog.Background = Palette.BgLog;
            _txtLog.Foreground = Palette.TextMain;
            _txtLog.BorderBrush = Palette.BorderSub;
            _txtLog.BorderThickness = new Thickness(1);
            _txtLog.Padding = new Thickness(8, 5, 8, 5);
            _txtLog.FontFamily = new FontFamily("Consolas, Microsoft YaHei UI");
            _txtLog.FontSize = 11.5;
            logSp.Children.Add(_txtLog);
            logCard.Child = logSp;
            Grid.SetRow(logCard, 4);
            root.Children.Add(logCard);

            // ---------- 5) Status ----------
            _lblStatus = new TextBlock { Text = "就绪", FontSize = 11.5, Foreground = Palette.TextMuted, Margin = new Thickness(2, 2, 0, 0) };
            Grid.SetRow(_lblStatus, 5);
            root.Children.Add(_lblStatus);
        }

        private Style MakeSlotItemStyle()
        {
            Style style = new Style(typeof(ListBoxItem));
            style.Setters.Add(new Setter(Control.BackgroundProperty, Brushes.Transparent));
            style.Setters.Add(new Setter(Control.BorderBrushProperty, Brushes.Transparent));
            style.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(0)));
            style.Setters.Add(new Setter(Control.MarginProperty, new Thickness(0, 0, 0, 7)));
            style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty, HorizontalAlignment.Stretch));
            style.Setters.Add(new Setter(Control.CursorProperty, Cursors.Hand));

            ControlTemplate tpl = new ControlTemplate(typeof(ListBoxItem));
            FrameworkElementFactory bd = new FrameworkElementFactory(typeof(Border), "ItemBd");
            bd.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Control.BackgroundProperty));
            bd.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(Control.BorderBrushProperty));
            bd.SetValue(Border.BorderThicknessProperty, new Thickness(1));
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(8));
            bd.SetValue(Border.PaddingProperty, new Thickness(10, 8, 10, 8));
            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            bd.AppendChild(cp);
            tpl.VisualTree = bd;

            Trigger sel = new Trigger { Property = ListBoxItem.IsSelectedProperty, Value = true };
            sel.Setters.Add(new Setter(Border.BackgroundProperty, Palette.BgCardInner, "ItemBd"));
            sel.Setters.Add(new Setter(Border.BorderBrushProperty, Palette.Emerald, "ItemBd"));
            tpl.Triggers.Add(sel);

            Trigger hov = new Trigger { Property = ListBoxItem.IsMouseOverProperty, Value = true };
            hov.Setters.Add(new Setter(Border.BackgroundProperty, Palette.BgCardInner, "ItemBd"));
            tpl.Triggers.Add(hov);

            style.Setters.Add(new Setter(Control.TemplateProperty, tpl));
            return style;
        }

        // ==================================================================
        // 状态 / UI 更新
        // ==================================================================
        private bool HasLoaded
        {
            get { return _connected && _api != null && _selectedUser != null && _snapshot != null && _snapshot.Active != null; }
        }

        private bool IsActiveSelected
        {
            get { return HasLoaded && _selectedSlot != null && _selectedSlot.Active; }
        }

        private void SetPill(string text, SolidColorBrush bg, SolidColorBrush border, SolidColorBrush fg)
        {
            if (_pillText == null) return;
            _pillText.Text = text;
            _pillText.Foreground = fg;
            _pillWrap.Background = bg;
            _pillWrap.BorderBrush = border;
        }

        private void SetNotice(string title, string body)
        {
            _noticeTitle = title ?? "";
            _noticeBody = body ?? "";
            UpdateControlStates();
        }

        private void UpdateControlStates()
        {
            if (_txtUrl == null) return;
            bool connected = _connected && _api != null;
            bool loaded = HasLoaded;
            bool selectedActive = loaded && _selectedSlot != null && _selectedSlot.Active;

            if (!_busy)
            {
                if (connected && loaded) SetPill("已连接 · 目标 " + _selectedUser.Username, Palette.EmeraldDark, Palette.Emerald, Palette.Emerald);
                else if (connected) SetPill("已连接 · 等待选择目标玩家", Palette.AmberDark, Palette.Amber, Palette.Amber);
                else SetPill("未连接", Palette.BgCardInner, Palette.BorderSub, Palette.TextMuted);
            }
            else
            {
                SetPill("处理中...", Palette.AmberDark, Palette.Amber, Palette.Amber);
            }

            _txtUrl.IsEnabled = !connected && !_busy;
            _txtUser.IsEnabled = !connected && !_busy;
            _pwd.IsEnabled = !connected && !_busy;
            _chkRemember.IsEnabled = !connected && !_busy;
            _btnConnect.IsEnabled = !_busy;
            _btnConnect.Content = connected ? "断开连接" : "连接并登录";
            _btnConnect.Background = connected ? Palette.SlateBtn : Palette.EmeraldDark;
            _btnConnect.BorderBrush = connected ? Palette.BorderSub : Palette.Emerald;

            _targetBar.Visibility = connected ? Visibility.Visible : Visibility.Collapsed;
            _cmbTargetUser.IsEnabled = connected && !_busy;
            _btnRefresh.IsEnabled = connected && !_busy;

            _noticeCard.Visibility = loaded ? Visibility.Collapsed : Visibility.Visible;
            _mainGrid.Visibility = loaded ? Visibility.Visible : Visibility.Collapsed;
            _lblNoticeTitle.Text = _noticeTitle;
            _lblNotice.Text = _noticeBody;

            _slotList.IsEnabled = loaded && !_busy;
            bool hasSelected = loaded && _selectedSlot != null;
            _txtRename.IsEnabled = hasSelected && !_busy;
            _btnRename.IsEnabled = hasSelected && !_busy;
            _btnSwitch.IsEnabled = hasSelected && !_selectedSlot.Active && !_busy;
            _btnProtect.IsEnabled = hasSelected && !_busy;
            _btnProtect.Content = (hasSelected && _selectedSlot.Protected) ? "解除保护" : "开启保护";

            bool editEnabled = loaded && selectedActive && !_busy;
            _txtGold.IsEnabled = editEnabled;
            _txtFree.IsEnabled = editEnabled;
            _txtJewelry.IsEnabled = editEnabled;
            _txtCatalyst.IsEnabled = editEnabled;
            _txtMileage.IsEnabled = editEnabled;
            _btnSetCurrency.IsEnabled = editEnabled;
            _txtLevel.IsEnabled = editEnabled;
            _btnSetLevel.IsEnabled = editEnabled;
            _txtItemType.IsEnabled = editEnabled;
            _txtItemId.IsEnabled = editEnabled;
            _txtItemCount.IsEnabled = editEnabled;
            _btnGrant.IsEnabled = editEnabled;
            _btnUnlockAll.IsEnabled = editEnabled;
        }

        private Border BuildSlotItem(SlotView s)
        {
            Border b = new Border();
            b.Background = Brushes.Transparent;
            b.CornerRadius = new CornerRadius(6);
            StackPanel sp = new StackPanel();
            TextBlock l1 = new TextBlock { FontSize = 13, FontWeight = FontWeights.SemiBold, Foreground = Palette.TextMain, TextTrimming = TextTrimming.CharacterEllipsis };
            l1.Inlines.Add(new Run("#" + s.SlotNo + " " + (s.Name.Length > 0 ? s.Name : "存档 " + s.Id)));
            if (s.Active) l1.Inlines.Add(new Run("  [当前激活]") { Foreground = Palette.Emerald, FontWeight = FontWeights.SemiBold });
            if (s.Protected) l1.Inlines.Add(new Run("  [已保护]") { Foreground = Palette.Amber, FontWeight = FontWeights.SemiBold });
            sp.Children.Add(l1);
            string lvl = s.Limited ? "-" : s.Level.ToString(CultureInfo.InvariantCulture);
            sp.Children.Add(new TextBlock
            {
                Text = "等级 " + lvl + " · 金币 " + s.Gold + " · 免费钻 " + s.FreeJewelry + (s.Limited ? "" : (" · 付费钻 " + s.Jewelry)),
                FontSize = 11.5,
                Foreground = Palette.TextMuted,
                Margin = new Thickness(0, 3, 0, 0)
            });
            sp.Children.Add(new TextBlock
            {
                Text = "角色 " + s.Characters + " · 服装 " + s.Costumes + " · 道具 " + s.Items + " · 装备 " + s.Equips + " · 邮件 " + s.Mails,
                FontSize = 11,
                Foreground = Palette.TextDim,
                Margin = new Thickness(0, 2, 0, 0)
            });
            b.Child = sp;
            return b;
        }

        private void PopulateSlotList()
        {
            _suppressSlotChange = true;
            _slotList.Items.Clear();
            ListBoxItem chosen = null;
            if (_snapshot != null && _snapshot.Slots != null)
            {
                foreach (SlotView s in _snapshot.Slots)
                {
                    ListBoxItem item = new ListBoxItem();
                    item.Content = BuildSlotItem(s);
                    item.Tag = s;
                    _slotList.Items.Add(item);
                    if (s.Id == _selectedSlotId) chosen = item;
                }
                if (chosen == null)
                {
                    foreach (object o in _slotList.Items)
                    {
                        ListBoxItem item = o as ListBoxItem;
                        SlotView s = item != null ? item.Tag as SlotView : null;
                        if (s != null && s.Id == _snapshot.ActiveSlotId) { chosen = item; break; }
                    }
                }
                if (chosen == null && _slotList.Items.Count > 0) chosen = _slotList.Items[0] as ListBoxItem;
            }
            _slotList.SelectedItem = chosen;
            _suppressSlotChange = false;
            SlotView selected = chosen != null ? chosen.Tag as SlotView : null;
            _selectedSlot = selected;
            _selectedSlotId = selected != null ? selected.Id : 0;
            if (selected != null) _txtRename.Text = selected.Name;
            UpdateSlotDetails();
        }

        private void UpdateSlotDetails()
        {
            if (_lblSlotDetail == null) return;
            if (_selectedSlot == null)
            {
                _lblSlotDetail.Text = "请选择一个槽位。";
            }
            else
            {
                _lblSlotDetail.Text = _selectedSlot.SummaryText();
            }
            UpdateEditTarget();
        }

        private void UpdateTargetInfo()
        {
            if (_lblTargetInfo == null) return;
            if (_selectedUser == null)
            {
                _lblTargetInfo.Text = "未选择目标玩家";
            }
            else
            {
                _lblTargetInfo.Text = "当前目标: " + _selectedUser.Username + "（" + (_selectedUser.IsAdmin ? "管理员" : "玩家")
                    + "，auth_user_id=" + _selectedUser.Id + "，存档 account " + _selectedUser.AccountId
                    + "，owner_index=" + _selectedUser.OwnerIndex + "）";
            }
        }

        private void UpdateEditTarget()
        {
            if (_lblEditTarget == null) return;
            if (!HasLoaded)
            {
                _lblEditTarget.Text = "";
                _lblEditHint.Text = "";
                return;
            }
            SlotView a = _snapshot.Active;
            StringBuilder sb = new StringBuilder();
            sb.AppendLine("目标玩家: " + _selectedUser.Username + "（" + (_selectedUser.IsAdmin ? "管理员" : "玩家") + "，auth_user_id=" + _selectedUser.Id + "，存档 account " + _selectedUser.AccountId + "）");
            sb.AppendLine("激活槽位: " + a.TitleText());
            sb.Append("等级 " + a.Level + " · 金币 " + a.Gold + " · 免费钻 " + a.FreeJewelry + " · 付费钻 " + a.Jewelry + " · 天赋药 " + a.Catalyst + " · 里程 " + a.Mileage);
            _lblEditTarget.Text = sb.ToString();

            if (_selectedSlot != null && !_selectedSlot.Active)
            {
                _lblEditHint.Foreground = Palette.Amber;
                _lblEditHint.Text = "注意：当前选中的槽位 #" + _selectedSlot.SlotNo + " 不是激活槽位，数据编辑已禁用。请先点击左侧「切换为当前槽位」或改选带 [当前激活] 标记的槽位；下方表单编辑的是激活槽位 " + a.TitleText() + "。";
            }
            else
            {
                _lblEditHint.Foreground = Palette.TextMuted;
                _lblEditHint.Text = "下方表单编辑的是当前激活槽位。所有写操作会先自动创建服务端 baseline 数据库快照（失败即中止），写入后重新读取并校验；全部需要二次确认。";
            }
        }

        private void FillForm(SlotView active)
        {
            if (_txtGold == null) return;
            if (active == null)
            {
                _txtGold.Text = ""; _txtFree.Text = ""; _txtJewelry.Text = ""; _txtCatalyst.Text = ""; _txtMileage.Text = ""; _txtLevel.Text = "";
                return;
            }
            _txtGold.Text = active.Gold.ToString(CultureInfo.InvariantCulture);
            _txtFree.Text = active.FreeJewelry.ToString(CultureInfo.InvariantCulture);
            _txtJewelry.Text = active.Jewelry.ToString(CultureInfo.InvariantCulture);
            _txtCatalyst.Text = active.Catalyst.ToString(CultureInfo.InvariantCulture);
            _txtMileage.Text = active.Mileage.ToString(CultureInfo.InvariantCulture);
            _txtLevel.Text = active.Level.ToString(CultureInfo.InvariantCulture);
        }

        /// <summary>应用新的快照到 UI；keepSelection=true 时尽量保留当前选中槽位（写操作后刷新）。</summary>
        private void ApplySnapshot(GameSnapshot snap, bool keepSelection)
        {
            _snapshot = snap;
            if (snap == null) { _selectedSlot = null; _selectedSlotId = 0; FillForm(null); PopulateSlotList(); UpdateTargetInfo(); UpdateControlStates(); return; }
            if (!keepSelection || _selectedSlotId == 0) _selectedSlotId = snap.ActiveSlotId;
            FillForm(snap.Active);
            PopulateSlotList();
            UpdateTargetInfo();
            UpdateControlStates();
        }

        private void PopulateUserCombo(UserView selected)
        {
            _suppressUserChange = true;
            _cmbTargetUser.Items.Clear();
            ComboBoxItem chosen = null;
            foreach (UserView u in _users)
            {
                ComboBoxItem item = new ComboBoxItem();
                item.Content = u.ToString();
                item.Tag = u;
                item.Foreground = Palette.TextMain;
                item.Background = Palette.BgCard;
                item.Padding = new Thickness(8, 5, 8, 5);
                if (!u.ValidSave)
                {
                    item.Foreground = Palette.TextDim;
                    item.Content = u.ToString() + "（不可选）";
                }
                _cmbTargetUser.Items.Add(item);
                if (selected != null && u.Id == selected.Id) chosen = item;
            }
            _cmbTargetUser.SelectedItem = chosen;
            _suppressUserChange = false;
        }

        private void ClearDataControls()
        {
            _slotList.Items.Clear();
            _lblSlotDetail.Text = "请选择一个槽位。";
            _txtRename.Text = "";
            _lblEditTarget.Text = "";
            _lblEditHint.Text = "";
            FillForm(null);
        }

        private void OnSlotSelectionChanged()
        {
            if (_suppressSlotChange) return;
            ListBoxItem item = _slotList.SelectedItem as ListBoxItem;
            SlotView s = item != null ? item.Tag as SlotView : null;
            _selectedSlot = s;
            _selectedSlotId = s != null ? s.Id : 0;
            if (s != null) _txtRename.Text = s.Name;
            UpdateSlotDetails();
            UpdateControlStates();
        }

        private void Log(string line)
        {
            if (string.IsNullOrEmpty(line)) return;
            Action act = delegate
            {
                if (_txtLog == null) return;
                _txtLog.AppendText("[" + DateTime.Now.ToString("HH:mm:ss") + "] " + line + "\r\n");
                _txtLog.ScrollToEnd();
            };
            if (Dispatcher.CheckAccess()) act();
            else Dispatcher.BeginInvoke(act);
        }

        private void SetBusy(bool busy, string status)
        {
            _busy = busy;
            if (!string.IsNullOrEmpty(status) && _lblStatus != null) _lblStatus.Text = status;
            Cursor = busy ? Cursors.Wait : Cursors.Arrow;
            UpdateControlStates();
        }

        // ==================================================================
        // 连接 / 目标玩家 / 刷新
        // ==================================================================
        private void OnRememberChanged()
        {
            if (_settings == null || _connected) return;
            _settings.Remember = _chkRemember.IsChecked == true;
            if (!_settings.Remember)
            {
                _settings.ClearSession();
                _settings.Save();
            }
        }

        private static bool SafeUrlEquals(string a, string b)
        {
            try { return string.Equals(AdminApi.NormalizeBaseUrl(a), AdminApi.NormalizeBaseUrl(b), StringComparison.OrdinalIgnoreCase); }
            catch { return false; }
        }

        private void OnConnectClicked()
        {
            if (_busy) return;
            if (_connected) { Disconnect(); return; }
            ConnectAsync();
        }

        private void ConnectAsync()
        {
            if (_busy) return;
            string url = (_txtUrl.Text ?? "").Trim();
            if (url.Length == 0)
            {
                SetNotice("请输入服务端地址", "服务端地址不能为空。请填写形如 http://127.0.0.1:8899 的基础地址。");
                return;
            }
            string user = (_txtUser.Text ?? "").Trim();
            string pass = _pwd.Password ?? "";
            bool remember = _chkRemember.IsChecked == true;
            string savedTarget = _settings.TargetUser ?? "";
            string savedSession = "";
            bool allowSaved = remember && pass.Length == 0 && !string.IsNullOrEmpty(_settings.ProtectedSession)
                && _settings.Username == user && SafeUrlEquals(_settings.Url, url);
            if (allowSaved) savedSession = _settings.ReadSession();

            SetBusy(true, "正在连接服务端...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                SessionLoadResult res = null;
                ApiException error = null;
                try { res = ConnectWorker(url, user, pass, savedSession, savedTarget); }
                catch (ApiException ex) { error = ex; }
                catch (Exception ex) { error = new ApiException("连接失败：" + ex.Message, "connection", 0); }
                Dispatcher.BeginInvoke(new Action(delegate
                {
                    SetBusy(false, "");
                    if (error != null) { HandleConnectError(url, error); return; }
                    ApplyConnected(res, remember);
                }));
            });
        }

        private SessionLoadResult ConnectWorker(string url, string user, string pass, string savedSession, string savedTarget)
        {
            AdminApi api = new AdminApi(url, 6000);
            bool authenticated = false;
            bool probed = false;
            if (!string.IsNullOrEmpty(savedSession))
            {
                api.SetSession(savedSession);
                probed = true;
                try
                {
                    if (api.IsAuthenticated()) authenticated = true;
                }
                catch (ApiException ex)
                {
                    if (ex.Kind == "connection") throw;
                }
            }
            if (!authenticated)
            {
                if (pass.Length == 0)
                {
                    if (!probed) api.IsAuthenticated(); // 探测服务端是否在线；离线/未启动时抛 connection
                    throw new ApiException("请输入管理员账号和密码，然后点击「连接并登录」。", "need_login", 0);
                }
                api.Login(user, pass);
                authenticated = true;
            }

            List<UserView> users = SnapshotBuilder.ParseUsers(api.ListUsers());
            int adminId = api.CurrentUser != null ? Json.Int(api.CurrentUser, "id", 0) : 0;
            UserView target = SnapshotBuilder.PickDefaultTarget(users, adminId, savedTarget);
            SessionLoadResult res = new SessionLoadResult();
            res.Api = api;
            res.Users = users;
            res.Target = target;
            res.TargetFromSaved = target != null && !string.IsNullOrEmpty(savedTarget)
                && string.Equals(target.Username, savedTarget, StringComparison.OrdinalIgnoreCase);
            if (target != null) res.Snapshot = FetchSnapshot(api, target);
            return res;
        }

        private void HandleConnectError(string url, ApiException ex)
        {
            if (ex.Kind == "need_login")
            {
                _lblStatus.Text = "服务端在线，等待登录";
                SetNotice("请输入管理员账号和密码", "已检测到服务端在线（" + url + "）。\n请输入管理员账号和密码，然后点击「连接并登录」。\n"
                    + "服务端地址默认 http://127.0.0.1:8899；若服务端未运行，请先通过 BD2Launcher.exe 启动自建服。");
                Log("服务端在线，但尚未登录。请输入管理员账号和密码。");
                return;
            }
            if (ex.Kind == "auth")
            {
                _lblStatus.Text = "登录失败";
                SetNotice("登录失败", "管理员登录失败：" + ex.Message + "\n\n"
                    + "请检查管理员账号与密码；默认管理员用户名 admin，密码见 server\\config\\server.json 的 auth.default_admin_password（若已修改请用新密码）。\n"
                    + "只有 role=admin 的账号可以操作存档修改器；服务端未启动时请先通过 BD2Launcher.exe 启动。");
                Log("登录失败：" + ex.Message);
                return;
            }
            if (ex.Kind == "usage")
            {
                _lblStatus.Text = "地址格式错误";
                SetNotice("服务端地址无效", ex.Message + "\n\n请填写形如 http://127.0.0.1:8899 的基础地址（不要带 /admin 以外的路径）。");
                Log("地址无效：" + ex.Message);
                return;
            }
            _lblStatus.Text = "连接失败";
            SetNotice("无法连接服务端", BuildConnectionHelp(url, ex));
            Log("连接失败：" + ex.Message);
        }

        private string BuildConnectionHelp(string url, ApiException ex)
        {
            StringBuilder sb = new StringBuilder();
            sb.AppendLine("无法连接到本机服务端：" + url);
            sb.AppendLine(ex.Message);
            sb.AppendLine();
            sb.AppendLine("请先启动本地自建服（存档修改器不会自动启动服务端或游戏）：");
            sb.AppendLine("1) 打开 BD2Launcher.exe，点击「打开自建服客户端」；或");
            sb.AppendLine("2) 在项目根目录运行：powershell -NoProfile -ExecutionPolicy Bypass -File server\\server_ctrl.ps1 -Action start");
            sb.AppendLine();
            sb.AppendLine("确认服务端启动后，再点击「连接并登录」。");
            sb.Append("若服务端已停止且希望离线修改，请使用命令行：python server\\tools\\save_editor.py --offline --help（需先关闭游戏并停止服务端）。");
            return sb.ToString();
        }

        private void ApplyConnected(SessionLoadResult res, bool remember)
        {
            _api = res.Api;
            _users = res.Users ?? new List<UserView>();
            _connected = true;
            _selectedUser = null;
            _snapshot = null;
            _selectedSlot = null;
            _selectedSlotId = 0;
            _txtLog.Clear();

            _settings.Url = _api.BaseUrl;
            _settings.Username = (_txtUser.Text ?? "").Trim();
            _settings.Remember = remember;
            if (remember) _settings.WriteSession(_api.GetSession());
            else _settings.ClearSession();

            if (res.Target != null)
            {
                if (!res.Target.IsAdmin || res.TargetFromSaved) _settings.TargetUser = res.Target.Username;
                _selectedUser = res.Target;
                _settings.Save();
                PopulateUserCombo(res.Target);
                _pwd.Password = "";
                _snapshot = res.Snapshot;
                _selectedSlotId = 0;
                ApplySnapshot(_snapshot, false);
                _lblStatus.Text = "已连接 · 目标玩家 " + res.Target.Username;
                Log("已连接服务端 " + _api.BaseUrl + "（" + (_api.CurrentUser != null ? Json.Str(_api.CurrentUser, "username", "admin") : "admin") + "）。");
                Log("目标玩家: " + res.Target.Username + "（auth_user_id=" + res.Target.Id + "，存档 account " + res.Target.AccountId
                    + "，owner_index=" + res.Target.OwnerIndex + "）"
                    + (res.Target.IsAdmin ? "。提示：当前目标是管理员自己的存档；如需改玩家请切换目标。" : (res.TargetFromSaved ? "。" : "（未指定时自动选择唯一玩家，默认不会改管理员自己的存档）。")));
            }
            else
            {
                _settings.Save();
                PopulateUserCombo(null);
                _pwd.Password = "";
                _snapshot = null;
                _selectedSlot = null;
                _selectedSlotId = 0;
                ClearDataControls();
                UpdateTargetInfo();
                if (_users.Count == 0)
                {
                    SetNotice("服务端没有可用账号", "已连接服务端，但 /admin/users 未返回任何 auth 用户；请先在管理后台创建账号或检查服务端状态。");
                    _lblStatus.Text = "无可用账号";
                }
                else
                {
                    SetNotice("请选择目标玩家", "检测到多个玩家账号。为避免误改管理员自己的存档，默认不会自动加载任何存档。\n\n请在上方「目标玩家」下拉框中选择要修改的账号（选择会记入本机设置；下次连接自动沿用）。\n选择 alice 等真实游戏账号后，才会加载其槽位与摘要。");
                    _lblStatus.Text = "请选择目标玩家";
                }
                Log("已连接服务端 " + _api.BaseUrl + "；存在多个玩家账号，等待选择目标玩家。");
                UpdateControlStates();
            }
        }

        private void Disconnect()
        {
            AdminApi old = _api;
            _settings.ClearSession();
            _settings.Save();
            ResetToDisconnected("已断开连接", "已断开与本地自建服的连接，并清除了本机保存的会话。\n\n请先通过 BD2Launcher.exe 启动服务端，再输入管理员账号与密码并点击「连接并登录」。");
            Log("已断开连接。");
            if (old != null)
            {
                ThreadPool.QueueUserWorkItem(delegate { try { old.Logout(); } catch { } });
            }
        }

        private void ResetToDisconnected(string title, string body)
        {
            _connected = false;
            _api = null;
            _users = new List<UserView>();
            _selectedUser = null;
            _snapshot = null;
            _selectedSlot = null;
            _selectedSlotId = 0;
            _pwd.Password = "";
            _suppressUserChange = true;
            _cmbTargetUser.Items.Clear();
            _suppressUserChange = false;
            ClearDataControls();
            UpdateTargetInfo();
            _lblStatus.Text = "未连接";
            SetNotice(title, body);
        }

        private void OnTargetUserChanged()
        {
            if (_suppressUserChange || !_connected || _busy) return;
            ComboBoxItem item = _cmbTargetUser.SelectedItem as ComboBoxItem;
            UserView u = item != null ? item.Tag as UserView : null;
            if (u == null)
            {
                _selectedUser = null;
                _snapshot = null;
                _selectedSlot = null;
                _selectedSlotId = 0;
                ClearDataControls();
                UpdateTargetInfo();
                SetNotice("请选择目标玩家", "请在上方「目标玩家」中选择要修改的账号。");
                return;
            }
            if (!u.ValidSave)
            {
                _selectedUser = null;
                _snapshot = null;
                _selectedSlot = null;
                _selectedSlotId = 0;
                ClearDataControls();
                UpdateTargetInfo();
                SetNotice("该账号没有有效存档", "账号 " + u.Username + "（auth_user_id=" + u.Id + "）未绑定有效的游戏存档（account_id=" + u.AccountId + "，owner_index=" + u.OwnerIndex + "）。\n操作已拒绝，避免服务端回退到其它槽位；请选择其他玩家，或先在管理后台处理该账号。");
                Log("目标账号 " + u.Username + " 未绑定有效存档，已拒绝加载。");
                return;
            }
            _selectedUser = u;
            _settings.TargetUser = u.Username;
            _settings.Save();
            // 切换目标时先清空旧目标数据，避免误读/误写。
            _snapshot = null;
            _selectedSlot = null;
            _selectedSlotId = 0;
            ClearDataControls();
            UpdateTargetInfo();
            LoadSnapshotAsync(u);
        }

        private void LoadSnapshotAsync(UserView target)
        {
            if (_busy || !_connected || _api == null || target == null) return;
            AdminApi api = _api;
            SetNotice("正在加载存档...", "正在读取目标玩家 " + target.Username + " 的槽位与摘要...");
            SetBusy(true, "正在读取 " + target.Username + " 的存档...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                GameSnapshot snap = null;
                ApiException error = null;
                try { snap = FetchSnapshot(api, target); }
                catch (ApiException ex) { error = ex; }
                catch (Exception ex) { error = new ApiException("读取存档失败：" + ex.Message, "connection", 0); }
                Dispatcher.BeginInvoke(new Action(delegate
                {
                    SetBusy(false, "");
                    if (error != null) { HandleReadError("读取存档", error); return; }
                    if (_selectedUser == null || _selectedUser.Id != target.Id) return;
                    _snapshot = snap;
                    _selectedSlotId = 0;
                    ApplySnapshot(snap, false);
                    _lblStatus.Text = "已加载 " + target.Username + " 的存档";
                    Log("已加载目标玩家 " + target.Username + "：槽位 " + snap.Slots.Count + " 个，当前激活槽位 " + (snap.Active != null ? snap.Active.TitleText() : "?"));
                }));
            });
        }

        private GameSnapshot FetchSnapshot(AdminApi api, UserView target)
        {
            api.TargetUserId = target.Id;
            List<Dictionary<string, object>> slots = api.ListSlots();
            Dictionary<string, object> summary = api.Summary();
            Dictionary<string, object> state = api.State();
            return SnapshotBuilder.Build(slots, summary, state);
        }

        private void RefreshAsync()
        {
            if (_busy || !_connected || _api == null) return;
            AdminApi api = _api;
            int keepId = _selectedUser != null ? _selectedUser.Id : 0;
            int adminId = api.CurrentUser != null ? Json.Int(api.CurrentUser, "id", 0) : 0;
            string savedTarget = _settings.TargetUser ?? "";
            SetBusy(true, "正在刷新用户与存档...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                List<UserView> users = null;
                UserView target = null;
                GameSnapshot snap = null;
                ApiException error = null;
                try
                {
                    users = SnapshotBuilder.ParseUsers(api.ListUsers());
                    if (keepId > 0)
                    {
                        foreach (UserView u in users)
                        {
                            if (u.Id == keepId && u.ValidSave) { target = u; break; }
                        }
                    }
                    if (target == null) target = SnapshotBuilder.PickDefaultTarget(users, adminId, savedTarget);
                    if (target != null) snap = FetchSnapshot(api, target);
                }
                catch (ApiException ex) { error = ex; }
                catch (Exception ex) { error = new ApiException("刷新失败：" + ex.Message, "connection", 0); }
                Dispatcher.BeginInvoke(new Action(delegate
                {
                    SetBusy(false, "");
                    if (error != null) { HandleReadError("刷新", error); return; }
                    _users = users;
                    _selectedUser = target;
                    PopulateUserCombo(target);
                    if (target != null)
                    {
                        if (!target.IsAdmin) _settings.TargetUser = target.Username;
                        _settings.Save();
                        _snapshot = snap;
                        _selectedSlotId = 0;
                        ApplySnapshot(snap, false);
                        _lblStatus.Text = "已刷新";
                        Log("已刷新：目标玩家 " + target.Username + "，槽位 " + snap.Slots.Count + " 个。");
                    }
                    else
                    {
                        _snapshot = null;
                        _selectedSlot = null;
                        _selectedSlotId = 0;
                        ClearDataControls();
                        UpdateTargetInfo();
                        if (_users.Count == 0) SetNotice("服务端没有可用账号", "已连接服务端，但 /admin/users 未返回任何 auth 用户。");
                        else SetNotice("请选择目标玩家", "检测到多个玩家账号。为避免误改管理员自己的存档，默认不会自动加载；请在上方「目标玩家」中选择。");
                        _lblStatus.Text = "请选择目标玩家";
                        Log("已刷新：存在多个玩家账号，等待选择目标玩家。");
                    }
                }));
            });
        }

        private void HandleReadError(string label, ApiException ex)
        {
            Log(label + " 失败：" + ex.Message);
            if (ex.Kind == "auth")
            {
                ResetToDisconnected("会话已失效", "管理员会话已失效或权限不足：" + ex.Message + "\n请重新输入管理员账号与密码并连接。");
            }
            MessageBox.Show(this, label + " 失败：\n" + ex.Message, label + "失败", MessageBoxButton.OK, MessageBoxImage.Error);
        }

        // ==================================================================
        // 写入通用流程
        // ==================================================================
        private void Require(bool ok, string message)
        {
            if (!ok) throw new ApiException("读回验证失败：" + message, "verify", 0);
        }

        private bool ConfirmWrite(string title, string details)
        {
            StringBuilder sb = new StringBuilder();
            sb.AppendLine("目标玩家: " + _selectedUser.Username + "（" + (_selectedUser.IsAdmin ? "管理员" : "玩家") + "，auth_user_id=" + _selectedUser.Id + "，存档 account " + _selectedUser.AccountId + "）");
            sb.AppendLine();
            sb.AppendLine(details);
            sb.AppendLine();
            sb.AppendLine("写入前会自动创建服务端 baseline 数据库快照（含数据库；创建/校验失败则中止写入），");
            sb.AppendLine("写入后会重新读取 /admin/slots、/admin/summary、/admin/state 并校验结果。");
            sb.Append("确认执行？");
            return MessageBox.Show(this, sb.ToString(), title, MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
        }

        private string CreateBaselineBackup(AdminApi api, UserView target, string label, string note)
        {
            string fullNote = (note ?? "") + "；目标用户 " + target.Username + "（auth_user_id=" + target.Id + "，account_id=" + target.AccountId + "）";
            Dictionary<string, object> doc;
            try
            {
                doc = api.SaveBaseline(label, fullNote);
            }
            catch (ApiException ex)
            {
                throw new ApiException("服务端备份失败，已中止写入（未修改任何数据）：" + ex.Message, "backup", ex.Status);
            }
            Dictionary<string, object> item = Json.Obj(doc, "item");
            string id = item != null ? Json.Str(item, "id", "") : "";
            if (id.Length == 0)
                throw new ApiException("服务端未返回备份 ID，已中止写入（未修改任何数据）。", "backup", 0);
            if (item == null || !Json.Bool(item, "has_db", false))
                throw new ApiException("服务端备份未包含数据库（has_db=false），已中止写入（未修改任何数据）。", "backup", 0);
            List<Dictionary<string, object>> listed = null;
            try { listed = api.ListBaselines(); }
            catch (ApiException ex)
            {
                throw new ApiException("备份后读取快照列表失败，已中止写入（未修改任何数据）：" + ex.Message, "backup", ex.Status);
            }
            bool found = false;
            foreach (Dictionary<string, object> b in listed)
            {
                if (Json.Str(b, "id", "") == id && Json.Bool(b, "has_db", false)) { found = true; break; }
            }
            if (!found)
                throw new ApiException("备份后读回校验失败：未在快照列表中找到刚创建的备份 " + id + "，已中止写入（未修改任何数据）。", "backup", 0);
            return id;
        }

        private void RunWriteAsync(string opLabel, string backupLabel, string backupNote, ApiAction action, SnapshotVerifier verify, WriteSuccessHandler onSuccess)
        {
            if (_busy || !_connected || _api == null || _selectedUser == null || _snapshot == null) return;
            AdminApi api = _api;
            UserView target = _selectedUser;
            int keepSlotId = _selectedSlotId;
            SetBusy(true, "正在执行：" + opLabel + "...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                string backupId = "";
                object result = null;
                GameSnapshot snap = null;
                string verifyText = "";
                ApiException error = null;
                try
                {
                    backupId = CreateBaselineBackup(api, target, backupLabel, backupNote);
                    Log("已创建服务端 baseline 快照: " + backupId + "（写入前自动备份）");
                    result = action(api);
                    snap = FetchSnapshot(api, target);
                    verifyText = verify(snap, result);
                    Log("读回验证通过：" + verifyText);
                }
                catch (ApiException ex) { error = ex; }
                catch (Exception ex) { error = new ApiException("操作失败：" + ex.Message, "http", 0); }
                Dispatcher.BeginInvoke(new Action(delegate
                {
                    SetBusy(false, error == null ? (opLabel + " 成功") : (opLabel + " 失败"));
                    if (error != null) { HandleWriteError(opLabel, error, backupId); return; }
                    if (_selectedUser == null || _selectedUser.Id != target.Id) return;
                    _selectedSlotId = keepSlotId;
                    ApplySnapshot(snap, true);
                    _lblStatus.Text = opLabel + " 成功";
                    onSuccess(result, snap, backupId);
                }));
            });
        }

        private void HandleWriteError(string opLabel, ApiException ex, string backupId)
        {
            Log(opLabel + " 失败：" + ex.Message + (backupId.Length > 0 ? "；已创建服务端备份 " + backupId : ""));
            StringBuilder sb = new StringBuilder();
            sb.AppendLine(opLabel + " 失败：");
            sb.AppendLine(ex.Message);
            if (backupId.Length > 0)
            {
                sb.AppendLine();
                sb.AppendLine("写入前已创建服务端 baseline 快照：" + backupId);
                sb.AppendLine("如需回滚：在管理后台「基线与快照」中还原，或运行：");
                sb.AppendLine("python server\\tools\\save_editor.py restore " + backupId + " --yes");
            }
            bool authLost = ex.Kind == "auth";
            string backupNote = backupId.Length > 0 ? ("\n已创建的服务端快照: " + backupId) : "";
            if (authLost)
            {
                ResetToDisconnected("会话已失效", "管理员会话已失效或权限不足：" + ex.Message + "\n请重新输入管理员账号与密码并连接。" + backupNote);
            }
            MessageBox.Show(this, sb.ToString().TrimEnd(), opLabel + "失败", MessageBoxButton.OK, MessageBoxImage.Error);
        }

        private void ShowWriteSuccess(string opLabel, string details, string backupId)
        {
            string msg = "操作成功：" + opLabel + "\n\n" + details + "\n\n服务端快照: " + backupId + "\n读回验证: 通过";
            Log(opLabel + " 成功；备份=" + backupId + "；" + details.Replace("\r", " ").Replace("\n", "；"));
            MessageBox.Show(this, msg, "操作成功", MessageBoxButton.OK, MessageBoxImage.Information);
        }

        private bool TryReadInt(TextBox box, string label, int min, int max, out int value)
        {
            value = 0;
            string raw = (box.Text ?? "").Trim();
            if (!int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out value))
            {
                MessageBox.Show(this, label + " 必须是整数（范围 " + min + ".." + max + "）。", "输入有误", MessageBoxButton.OK, MessageBoxImage.Warning);
                box.Focus();
                box.SelectAll();
                return false;
            }
            if (value < min || value > max)
            {
                MessageBox.Show(this, label + " 超出允许范围 [" + min + ", " + max + "]：" + value, "输入有误", MessageBoxButton.OK, MessageBoxImage.Warning);
                box.Focus();
                box.SelectAll();
                return false;
            }
            return true;
        }

        // ==================================================================
        // 货币 / 等级 / 发放 / 全解锁
        // ==================================================================
        private void OnSetCurrency()
        {
            if (_busy || !IsActiveSelected) return;
            int gold, free, jewelry, catalyst, mileage;
            if (!TryReadInt(_txtGold, "金币", 0, MaxCurrency, out gold)) return;
            if (!TryReadInt(_txtFree, "免费钻", 0, MaxCurrency, out free)) return;
            if (!TryReadInt(_txtJewelry, "付费钻", 0, MaxCurrency, out jewelry)) return;
            if (!TryReadInt(_txtCatalyst, "天赋药", 0, MaxCurrency, out catalyst)) return;
            if (!TryReadInt(_txtMileage, "里程", 0, MaxCurrency, out mileage)) return;
            SlotView active = _snapshot.Active;
            if (gold == active.Gold && free == active.FreeJewelry && jewelry == active.Jewelry && catalyst == active.Catalyst && mileage == active.Mileage)
            {
                MessageBox.Show(this, "货币数值与当前存档一致，无需写入。", "没有变化", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            string details = "槽位: " + active.TitleText() + "\n"
                + "金币: " + active.Gold + " -> " + gold + "\n"
                + "免费钻: " + active.FreeJewelry + " -> " + free + "\n"
                + "付费钻: " + active.Jewelry + " -> " + jewelry + "\n"
                + "天赋药: " + active.Catalyst + " -> " + catalyst + "\n"
                + "里程: " + active.Mileage + " -> " + mileage;
            if (!ConfirmWrite("确认设置货币", details)) return;
            string note = "操作：set-currency；" + active.TitleText() + "；值 " + gold + "/" + free + "/" + jewelry + "/" + catalyst + "/" + mileage;
            RunWriteAsync("设置货币", "存档修改器(GUI)自动备份·设置货币", note,
                delegate(AdminApi api) { return api.SetCurrency(gold, free, jewelry, catalyst, mileage); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView a = snap.Active;
                    Require(a != null, "找不到当前激活槽位");
                    Require(a.Gold == gold, "金币期望 " + gold + "，实际 " + a.Gold);
                    Require(a.FreeJewelry == free, "免费钻期望 " + free + "，实际 " + a.FreeJewelry);
                    Require(a.Jewelry == jewelry, "付费钻期望 " + jewelry + "，实际 " + a.Jewelry);
                    Require(a.Catalyst == catalyst, "天赋药期望 " + catalyst + "，实际 " + a.Catalyst);
                    Require(a.Mileage == mileage, "里程期望 " + mileage + "，实际 " + a.Mileage);
                    return "金币=" + gold + "，免费钻=" + free + "，付费钻=" + jewelry + "，天赋药=" + catalyst + "，里程=" + mileage;
                },
                delegate(object result, GameSnapshot snap, string backupId) { ShowWriteSuccess("设置货币", details, backupId); });
        }

        private void OnSetLevel()
        {
            if (_busy || !IsActiveSelected) return;
            int level;
            if (!TryReadInt(_txtLevel, "玩家等级", 1, MaxLevel, out level)) return;
            SlotView active = _snapshot.Active;
            if (level == active.Level)
            {
                MessageBox.Show(this, "玩家等级与当前存档一致，无需写入。", "没有变化", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            string details = "槽位: " + active.TitleText() + "\n玩家等级: " + active.Level + " -> " + level + "（exp=" + (level * 1000) + "）";
            if (!ConfirmWrite("确认设置等级", details)) return;
            string note = "操作：set-level；" + active.TitleText() + "；等级 " + active.Level + " -> " + level;
            RunWriteAsync("设置等级", "存档修改器(GUI)自动备份·设置等级", note,
                delegate(AdminApi api) { return api.SetLevel(level); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView a = snap.Active;
                    Require(a != null, "找不到当前激活槽位");
                    Require(a.Level == level, "等级期望 " + level + "，实际 " + a.Level);
                    Require(a.Exp == level * 1000, "经验期望 " + (level * 1000) + "，实际 " + a.Exp);
                    return "等级=" + level + "，exp=" + (level * 1000);
                },
                delegate(object result, GameSnapshot snap, string backupId) { ShowWriteSuccess("设置等级", details, backupId); });
        }

        private void OnGrantItem()
        {
            if (_busy || !IsActiveSelected) return;
            int itemType, itemId, count;
            if (!TryReadInt(_txtItemType, "itemType", 1, MaxItemType, out itemType)) return;
            if (!TryReadInt(_txtItemId, "itemId", 0, MaxItemId, out itemId)) return;
            if (!TryReadInt(_txtItemCount, "count", 1, MaxItemCount, out count)) return;
            SlotView active = _snapshot.Active;
            GameSnapshot beforeSnap = _snapshot;

            bool isCurrencyType = itemType == 2 || itemType == 3 || itemType == 4 || itemType == 12 || itemType == 20;
            bool isComplexType = itemType == 6 || itemType == 10 || itemType == 11;
            bool additiveStack = itemType == 1 || itemType == 5 || itemType == 8 || itemType == 13 || itemType == 25;

            string beforeLine;
            if (itemType == 3) beforeLine = "免费钻 " + active.FreeJewelry + " -> " + ((long)active.FreeJewelry + count);
            else if (itemType == 4) beforeLine = "金币 " + active.Gold + " -> " + ((long)active.Gold + count);
            else if (isCurrencyType)
            {
                int beforeCur = itemType == 2 ? active.Jewelry : (itemType == 12 ? active.Catalyst : active.Mileage);
                beforeLine = "货币值 " + beforeCur + " -> " + ((long)beforeCur + count);
            }
            else if (isComplexType) beforeLine = "由服务端按领域规则结算（角色/服装/装备等）；将校验数量不减少";
            else
            {
                int beforeTotal = SnapshotBuilder.ItemTotal(beforeSnap, itemType, itemId);
                beforeLine = "当前 (Type=" + itemType + ", Id=" + itemId + ") 总数 " + beforeTotal + " -> " + ((long)beforeTotal + count);
            }

            // 与 CLI 一致的输入上限保护
            if (itemType == 3 && (long)active.FreeJewelry + count > MaxCurrency)
            {
                MessageBox.Show(this, "发放后免费钻将超过允许上限 " + MaxCurrency + "；已拒绝执行。", "超出范围", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            if (itemType == 4 && (long)active.Gold + count > MaxCurrency)
            {
                MessageBox.Show(this, "发放后金币将超过允许上限 " + MaxCurrency + "；已拒绝执行。", "超出范围", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            if (isCurrencyType && itemType != 3 && itemType != 4)
            {
                int beforeCur = itemType == 2 ? active.Jewelry : (itemType == 12 ? active.Catalyst : active.Mileage);
                if ((long)beforeCur + count > MaxCurrency)
                {
                    MessageBox.Show(this, "发放后货币值将超过允许上限 " + MaxCurrency + "；已拒绝执行。", "超出范围", MessageBoxButton.OK, MessageBoxImage.Warning);
                    return;
                }
            }
            if (additiveStack)
            {
                int beforeTotal = SnapshotBuilder.ItemTotal(beforeSnap, itemType, itemId);
                if ((long)beforeTotal + count > MaxItemStack)
                {
                    MessageBox.Show(this, "发放后该道具总数将达到 " + ((long)beforeTotal + count) + "，超过上限 " + MaxItemStack + "；请减少数量。", "超出范围", MessageBoxButton.OK, MessageBoxImage.Warning);
                    return;
                }
            }

            string details = "槽位: " + active.TitleText() + "\n发放: itemType=" + itemType + "，itemId=" + itemId + "，count=" + count + "\n" + beforeLine;
            if (!ConfirmWrite("确认发放道具/货币", details)) return;
            string note = "操作：grant-item；" + active.TitleText() + "；type=" + itemType + " id=" + itemId + " x" + count;
            int beforeGold = active.Gold;
            int beforeFree = active.FreeJewelry;
            int beforeJewelry = active.Jewelry;
            int beforeCatalyst = active.Catalyst;
            int beforeMileage = active.Mileage;
            int beforeChar = active.Characters;
            int beforeCostume = active.Costumes;
            int beforeEquip = active.Equips;
            RunWriteAsync("发放道具", "存档修改器(GUI)自动备份·发放道具", note,
                delegate(AdminApi api) { return api.GrantItem(itemType, itemId, count); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView a = snap.Active;
                    Require(a != null, "找不到当前激活槽位");
                    Dictionary<string, object> rd = result as Dictionary<string, object>;
                    if (itemType == 3)
                    {
                        int exp = beforeFree + count;
                        Require(a.FreeJewelry == exp, "免费钻期望 " + exp + "，实际 " + a.FreeJewelry);
                        return "免费钻=" + a.FreeJewelry;
                    }
                    if (itemType == 4)
                    {
                        int exp = beforeGold + count;
                        Require(a.Gold == exp, "金币期望 " + exp + "，实际 " + a.Gold);
                        return "金币=" + a.Gold;
                    }
                    if (itemType == 2 || itemType == 12 || itemType == 20)
                    {
                        int beforeCur = itemType == 2 ? beforeJewelry : (itemType == 12 ? beforeCatalyst : beforeMileage);
                        int actual = itemType == 2 ? a.Jewelry : (itemType == 12 ? a.Catalyst : a.Mileage);
                        Require(actual == beforeCur + count, "货币值期望 " + (beforeCur + count) + "，实际 " + actual);
                        return "货币值=" + actual;
                    }
                    if (itemType == 6)
                    {
                        Require(a.Characters >= beforeChar, "角色数量减少：" + beforeChar + " -> " + a.Characters);
                        return "角色 " + beforeChar + " -> " + a.Characters;
                    }
                    if (itemType == 10)
                    {
                        Require(a.Equips >= beforeEquip, "装备数量减少：" + beforeEquip + " -> " + a.Equips);
                        return "装备 " + beforeEquip + " -> " + a.Equips;
                    }
                    if (itemType == 11)
                    {
                        Require(a.Costumes >= beforeCostume, "服装数量减少：" + beforeCostume + " -> " + a.Costumes);
                        return "服装 " + beforeCostume + " -> " + a.Costumes;
                    }
                    int afterTotal = SnapshotBuilder.ItemTotal(snap, itemType, itemId);
                    int serverCount = rd != null ? Json.Int(rd, "Count", -1) : -1;
                    Require(afterTotal == serverCount, "道具总数与服务端返回不一致（服务端 Count=" + serverCount + "，读回=" + afterTotal + "）");
                    if (additiveStack)
                    {
                        int beforeTotal = SnapshotBuilder.ItemTotal(beforeSnap, itemType, itemId);
                        Require(afterTotal == beforeTotal + count, "道具总数期望 " + (beforeTotal + count) + "，实际 " + afterTotal);
                    }
                    return "道具总数=" + afterTotal;
                },
                delegate(object result, GameSnapshot snap, string backupId) { ShowWriteSuccess("发放道具", details, backupId); });
        }

        private void OnUnlockAll()
        {
            if (_busy || !IsActiveSelected) return;
            SlotView active = _snapshot.Active;
            string details = "槽位: " + active.TitleText() + "\n当前卡带: 已解锁 " + active.PacksUnlocked + "/" + active.PacksTotal + "\n将调用服务端 unlock_all 解锁全部卡带（clear_quest_count=9999）。";
            if (!ConfirmWrite("确认解锁全部卡带", details)) return;
            GameSnapshot beforeSnap = _snapshot;
            string note = "操作：unlock-all；" + active.TitleText() + "；当前已解锁 " + active.PacksUnlocked + "/" + active.PacksTotal;
            RunWriteAsync("解锁全部卡带", "存档修改器(GUI)自动备份·全解锁卡带", note,
                delegate(AdminApi api) { return api.UnlockAll(); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView a = snap.Active;
                    Require(a != null, "找不到当前激活槽位");
                    Dictionary<string, object> rd = result as Dictionary<string, object>;
                    int target = rd != null ? Json.Int(rd, "packs", -1) : -1;
                    Require(target >= 0, "服务端未返回解锁卡带数量（packs）");
                    Require(a.PacksUnlocked >= target, "已解锁卡带期望 >= " + target + "，实际 " + a.PacksUnlocked);
                    int fully = 0;
                    List<Dictionary<string, object>> packs = Json.GetObjects(snap.StateRaw, "packs");
                    foreach (Dictionary<string, object> p in packs)
                    {
                        if (Json.Bool(p, "is_buy", false) && Json.Int(p, "clear_quest_count", 0) >= 9999) fully++;
                    }
                    Require(fully >= target, "clear_quest_count>=9999 的卡带期望 >= " + target + "，实际 " + fully);
                    return "已解锁 " + a.PacksUnlocked + "/" + a.PacksTotal + "（服务端目标 " + target + "）";
                },
                delegate(object result, GameSnapshot snap, string backupId)
                {
                    string msg = "槽位: " + snap.Active.TitleText() + "\n卡带: 已解锁 " + snap.Active.PacksUnlocked + "/" + snap.Active.PacksTotal;
                    ShowWriteSuccess("解锁全部卡带", msg, backupId);
                });
        }

        // ==================================================================
        // 槽位操作：切换 / 重命名 / 保护
        // ==================================================================
        private void OnSwitchSlot()
        {
            if (_busy || !_connected || _selectedSlot == null || _selectedSlot.Active) return;
            SlotView targetSlot = _selectedSlot;
            string details = "将槽位 " + targetSlot.TitleText() + " 切换为目标玩家 " + _selectedUser.Username + " 的当前激活槽位。\n切换后请重启游戏客户端以加载新存档。";
            if (!ConfirmWrite("确认切换当前槽位", details)) return;
            string note = "操作：switch；槽位 " + targetSlot.TitleText();
            RunWriteAsync("切换槽位", "存档修改器(GUI)自动备份·切换槽位", note,
                delegate(AdminApi api) { return api.SwitchSlot(targetSlot.Id); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView a = snap.Active;
                    Require(a != null && a.Id == targetSlot.Id && a.Active, "切换后激活槽位期望 id=" + targetSlot.Id + "，实际 " + (a != null ? a.Id : -1));
                    SlotView s = SnapshotBuilder.FindSlot(snap, targetSlot.Id);
                    Require(s != null && s.Active, "切换后槽位列表中的激活标记不正确");
                    return "当前激活槽位 " + a.TitleText();
                },
                delegate(object result, GameSnapshot snap, string backupId)
                {
                    string msg = "当前激活槽位: " + snap.Active.TitleText() + "\n\n请重启游戏客户端以加载新存档（服务端已切换到该槽位）。";
                    ShowWriteSuccess("切换槽位", msg, backupId);
                });
        }

        private void OnRename()
        {
            if (_busy || !_connected || _selectedSlot == null) return;
            string name = (_txtRename.Text ?? "").Trim();
            if (name.Length == 0)
            {
                MessageBox.Show(this, "槽位名称不能为空。", "输入有误", MessageBoxButton.OK, MessageBoxImage.Warning);
                _txtRename.Focus();
                return;
            }
            if (name.Length > MaxSlotName)
            {
                MessageBox.Show(this, "槽位名称过长（最多 " + MaxSlotName + " 个字符）。", "输入有误", MessageBoxButton.OK, MessageBoxImage.Warning);
                _txtRename.Focus();
                return;
            }
            foreach (char ch in name)
            {
                if (ch < 32)
                {
                    MessageBox.Show(this, "槽位名称不能包含换行或控制字符。", "输入有误", MessageBoxButton.OK, MessageBoxImage.Warning);
                    _txtRename.Focus();
                    return;
                }
            }
            SlotView targetSlot = _selectedSlot;
            if (name == targetSlot.Name)
            {
                MessageBox.Show(this, "槽位名称未发生变化，无需写入。", "没有变化", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            string details = "槽位 id=" + targetSlot.Id + "\n名称: 「" + targetSlot.Name + "」 -> 「" + name + "」\n（仅改名槽位显示名称，不会修改游戏账号 UserId 昵称）";
            if (!ConfirmWrite("确认重命名槽位", details)) return;
            string note = "操作：rename；槽位 id=" + targetSlot.Id + "；「" + targetSlot.Name + "」 -> 「" + name + "」";
            RunWriteAsync("重命名槽位", "存档修改器(GUI)自动备份·重命名槽位", note,
                delegate(AdminApi api) { return api.RenameSlot(targetSlot.Id, name); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView s = SnapshotBuilder.FindSlot(snap, targetSlot.Id);
                    Require(s != null, "重命名后找不到槽位 id=" + targetSlot.Id);
                    Require(s.Name == name, "槽位名称期望「" + name + "」，实际「" + s.Name + "」");
                    if (s.Active) Require(snap.Active != null && snap.Active.Name == name, "激活槽位摘要中的名称未同步");
                    return "槽位名称「" + name + "」";
                },
                delegate(object result, GameSnapshot snap, string backupId)
                {
                    SlotView s = SnapshotBuilder.FindSlot(snap, targetSlot.Id);
                    string msg = "槽位 id=" + targetSlot.Id + "\n名称: 「" + targetSlot.Name + "」 -> 「" + (s != null ? s.Name : name) + "」";
                    ShowWriteSuccess("重命名槽位", msg, backupId);
                });
        }

        private void OnProtectSlot()
        {
            if (_busy || !_connected || _selectedSlot == null) return;
            SlotView targetSlot = _selectedSlot;
            bool want = !targetSlot.Protected;
            string details = "槽位 " + targetSlot.TitleText() + "\n" + (want ? "开启" : "解除") + "保护锁。";
            if (!ConfirmWrite(want ? "确认开启保护锁" : "确认解除保护锁", details)) return;
            string note = "操作：protect；槽位 " + targetSlot.TitleText() + "；protected=" + (want ? "true" : "false");
            RunWriteAsync(want ? "开启保护锁" : "解除保护锁", "存档修改器(GUI)自动备份·槽位保护", note,
                delegate(AdminApi api) { return api.ProtectSlot(targetSlot.Id, want); },
                delegate(GameSnapshot snap, object result)
                {
                    SlotView s = SnapshotBuilder.FindSlot(snap, targetSlot.Id);
                    Require(s != null, "操作后找不到槽位 id=" + targetSlot.Id);
                    Require(s.Protected == want, "保护状态期望 " + (want ? "开启" : "关闭") + "，实际 " + (s.Protected ? "开启" : "关闭"));
                    return "保护锁=" + (want ? "开启" : "关闭");
                },
                delegate(object result, GameSnapshot snap, string backupId)
                {
                    SlotView s = SnapshotBuilder.FindSlot(snap, targetSlot.Id);
                    string msg = "槽位 " + (s != null ? s.TitleText() : targetSlot.TitleText()) + "\n保护锁: " + (want ? "已开启" : "已解除");
                    ShowWriteSuccess(want ? "开启保护锁" : "解除保护锁", msg, backupId);
                });
        }
    }
}

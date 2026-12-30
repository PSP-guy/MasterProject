using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Media;

[assembly: System.Reflection.AssemblyTitle("棕色尘埃2 存档修改器")]
[assembly: System.Reflection.AssemblyDescription("BrownDust2 本地私服存档修改器（安全在线 Admin API）")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

namespace BD2SaveEditor
{
    internal static class AppInfo
    {
        public const string Version = "1.0.0";
    }

    // 与 launcher/src/Models.cs 保持一致配色，确保独立可执行文件与主启动器视觉统一。
    internal static class Palette
    {
        public static readonly SolidColorBrush BgWindow    = Freeze(Color.FromRgb(11, 17, 32));
        public static readonly SolidColorBrush BgHeader    = Freeze(Color.FromRgb(15, 23, 42));
        public static readonly SolidColorBrush BgCard      = Freeze(Color.FromRgb(22, 32, 51));
        public static readonly SolidColorBrush BgCardInner = Freeze(Color.FromRgb(30, 41, 59));
        public static readonly SolidColorBrush BgLog       = Freeze(Color.FromRgb(9, 13, 24));
        public static readonly SolidColorBrush BorderSub   = Freeze(Color.FromRgb(51, 65, 85));
        public static readonly SolidColorBrush TextMain    = Freeze(Color.FromRgb(241, 245, 249));
        public static readonly SolidColorBrush TextMuted   = Freeze(Color.FromRgb(148, 163, 184));
        public static readonly SolidColorBrush TextDim     = Freeze(Color.FromRgb(100, 116, 139));

        public static readonly SolidColorBrush Emerald     = Freeze(Color.FromRgb(16, 185, 129));
        public static readonly SolidColorBrush EmeraldDark = Freeze(Color.FromRgb(6, 78, 59));
        public static readonly SolidColorBrush Sky         = Freeze(Color.FromRgb(56, 189, 248));
        public static readonly SolidColorBrush SkyDark     = Freeze(Color.FromRgb(12, 74, 110));
        public static readonly SolidColorBrush Violet      = Freeze(Color.FromRgb(167, 139, 250));
        public static readonly SolidColorBrush VioletDark  = Freeze(Color.FromRgb(76, 29, 149));
        public static readonly SolidColorBrush Amber       = Freeze(Color.FromRgb(245, 158, 11));
        public static readonly SolidColorBrush AmberDark   = Freeze(Color.FromRgb(120, 53, 15));
        public static readonly SolidColorBrush Rose        = Freeze(Color.FromRgb(244, 63, 94));
        public static readonly SolidColorBrush RoseDark    = Freeze(Color.FromRgb(136, 19, 55));
        public static readonly SolidColorBrush SlateBtn    = Freeze(Color.FromRgb(30, 41, 59));

        private static SolidColorBrush Freeze(Color c)
        {
            SolidColorBrush b = new SolidColorBrush(c);
            b.Freeze();
            return b;
        }
    }

    /// <summary>可预期的业务错误；Kind 用于 UI 选择提示方式（connection/auth/backup/verify/...）。</summary>
    internal sealed class ApiException : Exception
    {
        public readonly string Kind;
        public readonly int Status;

        public ApiException(string message, string kind, int status)
            : base(message)
        {
            Kind = string.IsNullOrEmpty(kind) ? "http" : kind;
            Status = status;
        }
    }

    /// <summary>JSON 小工具：统一 JavaScriptSerializer 参数，避免 dynamic 与 C# 6+ 语法。</summary>
    internal static class Json
    {
        private static JavaScriptSerializer NewSerializer()
        {
            JavaScriptSerializer s = new JavaScriptSerializer();
            s.MaxJsonLength = int.MaxValue;
            s.RecursionLimit = 200;
            return s;
        }

        public static Dictionary<string, object> ParseObject(string text)
        {
            if (string.IsNullOrEmpty(text)) return new Dictionary<string, object>();
            object o = NewSerializer().DeserializeObject(text);
            Dictionary<string, object> d = o as Dictionary<string, object>;
            return d ?? new Dictionary<string, object>();
        }

        public static string Serialize(object value)
        {
            return NewSerializer().Serialize(value);
        }

        public static Dictionary<string, object> Obj(Dictionary<string, object> d, string key)
        {
            object v;
            if (d != null && d.TryGetValue(key, out v)) return v as Dictionary<string, object>;
            return null;
        }

        public static List<Dictionary<string, object>> Objects(object value)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            IEnumerable en = value as IEnumerable;
            if (en == null || value is string || value is Dictionary<string, object>) return list;
            foreach (object it in en)
            {
                Dictionary<string, object> d = it as Dictionary<string, object>;
                if (d != null) list.Add(d);
            }
            return list;
        }

        public static List<Dictionary<string, object>> GetObjects(Dictionary<string, object> d, string key)
        {
            object v;
            if (d != null && d.TryGetValue(key, out v)) return Objects(v);
            return new List<Dictionary<string, object>>();
        }

        public static string Str(Dictionary<string, object> d, string key, string def)
        {
            object v;
            if (d != null && d.TryGetValue(key, out v) && v != null)
            {
                return Convert.ToString(v, CultureInfo.InvariantCulture);
            }
            return def;
        }

        public static long Long(Dictionary<string, object> d, string key, long def)
        {
            object v;
            if (d == null || !d.TryGetValue(key, out v) || v == null) return def;
            try
            {
                if (v is bool) return ((bool)v) ? 1L : 0L;
                string s = v as string;
                if (s != null)
                {
                    long r;
                    if (long.TryParse(s.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out r)) return r;
                    return def;
                }
                return Convert.ToInt64(v, CultureInfo.InvariantCulture);
            }
            catch
            {
                return def;
            }
        }

        public static int Int(Dictionary<string, object> d, string key, int def)
        {
            return (int)Long(d, key, def);
        }

        public static bool Bool(Dictionary<string, object> d, string key, bool def)
        {
            object v;
            if (d == null || !d.TryGetValue(key, out v) || v == null) return def;
            if (v is bool) return (bool)v;
            string s = v as string;
            if (s != null)
            {
                string t = s.Trim().ToLowerInvariant();
                return t == "1" || t == "true" || t == "yes" || t == "on";
            }
            try
            {
                return Convert.ToInt64(v, CultureInfo.InvariantCulture) != 0;
            }
            catch
            {
                return def;
            }
        }

        public static bool Has(Dictionary<string, object> d, string key)
        {
            return d != null && d.ContainsKey(key) && d[key] != null;
        }
    }

    /// <summary>
    /// 本机设置（%APPDATA%\BD2SaveEditor\settings.json）：
    /// 仅保存 URL、用户名、上次目标玩家、记住会话开关；**绝不保存明文密码**。
    /// 会话 Cookie 用 Windows DPAPI（CurrentUser）加密后保存，可被同机同用户解出。
    /// </summary>
    internal sealed class AppSettings
    {
        public string Url = "http://127.0.0.1:8899";
        public string Username = "admin";
        public string TargetUser = "";
        public bool Remember = true;
        public string ProtectedSession = "";

        public static string DataDir
        {
            get
            {
                string b = "";
                try { b = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData); } catch { }
                if (string.IsNullOrEmpty(b)) b = Environment.CurrentDirectory;
                return Path.Combine(b, "BD2SaveEditor");
            }
        }

        public static string FilePath { get { return Path.Combine(DataDir, "settings.json"); } }

        public static AppSettings Load()
        {
            AppSettings s = new AppSettings();
            try
            {
                if (File.Exists(FilePath))
                {
                    Dictionary<string, object> d = Json.ParseObject(File.ReadAllText(FilePath, Encoding.UTF8));
                    s.Url = Json.Str(d, "url", s.Url);
                    s.Username = Json.Str(d, "username", s.Username);
                    s.TargetUser = Json.Str(d, "target_user", "");
                    s.Remember = Json.Bool(d, "remember", true);
                    s.ProtectedSession = Json.Str(d, "session", "");
                }
            }
            catch { }
            if (string.IsNullOrEmpty(s.Url)) s.Url = "http://127.0.0.1:8899";
            if (string.IsNullOrEmpty(s.Username)) s.Username = "admin";
            return s;
        }

        public void Save()
        {
            try
            {
                Directory.CreateDirectory(DataDir);
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["url"] = Url ?? "";
                d["username"] = Username ?? "";
                d["target_user"] = TargetUser ?? "";
                d["remember"] = Remember;
                d["session"] = ProtectedSession ?? "";
                File.WriteAllText(FilePath, Json.Serialize(d), new UTF8Encoding(false));
            }
            catch { }
        }

        public string ReadSession()
        {
            if (string.IsNullOrEmpty(ProtectedSession)) return "";
            try
            {
                byte[] raw = Convert.FromBase64String(ProtectedSession);
                byte[] plain = ProtectedData.Unprotect(raw, null, DataProtectionScope.CurrentUser);
                return Encoding.UTF8.GetString(plain);
            }
            catch
            {
                return "";
            }
        }

        public void WriteSession(string sid)
        {
            if (string.IsNullOrEmpty(sid))
            {
                ProtectedSession = "";
                return;
            }
            try
            {
                byte[] enc = ProtectedData.Protect(Encoding.UTF8.GetBytes(sid), null, DataProtectionScope.CurrentUser);
                ProtectedSession = Convert.ToBase64String(enc);
            }
            catch
            {
                ProtectedSession = "";
            }
        }

        public void ClearSession()
        {
            ProtectedSession = "";
        }
    }

    /// <summary>
    /// Admin HTTP 客户端：Cookie 会话 + JSON；多用户目标解析通过 X-Target-User-Id 请求头。
    /// 说明：server/admin.py 的 _resolve_target 在 body/query 之后读取 X-Target-User-Id，
    /// 因此 GET（/admin/slots、/admin/summary、/admin/state）与 POST 写接口可用同一请求头切换目标，
    /// 无需修改服务端代码。
    /// </summary>
    internal sealed class AdminApi
    {
        private readonly string _baseUrl;
        private readonly int _timeoutMs;
        private CookieContainer _cookies = new CookieContainer();

        public int TargetUserId = 0;
        public Dictionary<string, object> CurrentUser;

        public string BaseUrl { get { return _baseUrl; } }

        public AdminApi(string baseUrl, int timeoutMs)
        {
            _baseUrl = NormalizeBaseUrl(baseUrl);
            _timeoutMs = timeoutMs > 0 ? timeoutMs : 6000;
        }

        public static string NormalizeBaseUrl(string raw)
        {
            string t = (raw ?? "").Trim();
            if (t.Length == 0) throw new ApiException("服务端地址不能为空，例如 http://127.0.0.1:8899。", "usage", 0);
            if (t.IndexOf("://", StringComparison.Ordinal) < 0) t = "http://" + t;
            Uri uri;
            if (!Uri.TryCreate(t, UriKind.Absolute, out uri))
                throw new ApiException("服务端地址格式非法：" + raw, "usage", 0);
            if (uri.Scheme != "http" && uri.Scheme != "https")
                throw new ApiException("服务端地址仅支持 http:// 或 https://。", "usage", 0);
            string path = uri.AbsolutePath.TrimEnd('/');
            if (path.Length > 0 && path != "/admin")
                throw new ApiException("服务端地址应填写基础地址（如 http://127.0.0.1:8899），不要附带其它路径。", "usage", 0);
            return uri.Scheme + "://" + uri.Authority;
        }

        // 底层发送：只对“连不上/读不到响应”抛 connection 类错误；HTTP 状态交给上层判断。
        private Dictionary<string, object> Send(string method, string path, object body, out int status)
        {
            status = 0;
            HttpWebRequest req;
            byte[] payload = null;
            try
            {
                req = (HttpWebRequest)WebRequest.Create(_baseUrl + path);
                req.Method = method;
                req.Timeout = _timeoutMs;
                req.ReadWriteTimeout = _timeoutMs;
                req.Proxy = null;
                req.CookieContainer = _cookies;
                req.AllowAutoRedirect = false;
                req.KeepAlive = false;
                req.UserAgent = "BD2SaveEditor/" + AppInfo.Version;
                req.Accept = "application/json";
                if (TargetUserId > 0)
                    req.Headers["X-Target-User-Id"] = TargetUserId.ToString(CultureInfo.InvariantCulture);
                if (body != null)
                {
                    string json = Json.Serialize(body);
                    payload = Encoding.UTF8.GetBytes(json);
                    req.ContentType = "application/json; charset=utf-8";
                    req.ContentLength = payload.Length;
                }
            }
            catch (ApiException) { throw; }
            catch (Exception ex)
            {
                throw new ApiException("无法构造请求：" + ex.Message, "usage", 0);
            }

            HttpWebResponse resp = null;
            try
            {
                if (payload != null)
                {
                    using (Stream rs = req.GetRequestStream()) { rs.Write(payload, 0, payload.Length); }
                }
                resp = (HttpWebResponse)req.GetResponse();
            }
            catch (WebException wex)
            {
                resp = wex.Response as HttpWebResponse;
                if (resp == null)
                {
                    throw new ApiException(
                        "无法连接服务端 " + _baseUrl + "。请先通过 BD2Launcher.exe 启动自建服（或运行 server\\server_ctrl.ps1 -Action start），确认服务可用后重试。",
                        "connection", 0);
                }
            }
            catch (ApiException) { throw; }
            catch (Exception ex)
            {
                throw new ApiException("请求服务端失败：" + ex.Message, "connection", 0);
            }

            string text = "";
            try
            {
                using (resp)
                {
                    status = (int)resp.StatusCode;
                    using (Stream st = resp.GetResponseStream())
                    {
                        if (st != null)
                        {
                            using (StreamReader sr = new StreamReader(st, Encoding.UTF8)) text = sr.ReadToEnd();
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                throw new ApiException("读取服务端响应失败：" + ex.Message, "connection", 0);
            }

            try
            {
                return Json.ParseObject(text);
            }
            catch
            {
                Dictionary<string, object> bad = new Dictionary<string, object>();
                bad["ok"] = false;
                bad["error"] = "服务端返回了无法解析的响应（HTTP " + status + "）";
                return bad;
            }
        }

        private Dictionary<string, object> Request(string method, string path, object body)
        {
            int status;
            Dictionary<string, object> doc = Send(method, path, body, out status);
            string err = Json.Str(doc, "error", "");
            if (status == 401)
                throw new ApiException("认证失败或会话已失效：" + (err.Length > 0 ? err : "unauthorized"), "auth", 401);
            if (status == 403)
                throw new ApiException("权限不足：" + (err.Length > 0 ? err : "forbidden"), "auth", 403);
            bool okFlag = true;
            if (doc.ContainsKey("ok")) okFlag = Json.Bool(doc, "ok", true);
            if (status >= 400 || !okFlag)
            {
                string msg = "服务端拒绝请求（HTTP " + status + "）：" + (err.Length > 0 ? err : "未知错误");
                throw new ApiException(msg, status == 400 ? "validation" : "http", status);
            }
            return doc;
        }

        public Dictionary<string, object> Get(string path) { return Request("GET", path, null); }
        public Dictionary<string, object> Post(string path, object body) { return Request("POST", path, body ?? new Dictionary<string, object>()); }

        public Dictionary<string, object> Login(string username, string password)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["username"] = username;
            body["password"] = password;
            int status;
            Dictionary<string, object> doc = Send("POST", "/auth/api/login", body, out status);
            if (status != 200 || !Json.Bool(doc, "ok", false))
            {
                string err = Json.Str(doc, "error", "");
                throw new ApiException("管理员登录失败：" + (err.Length > 0 ? err : "用户名或密码错误"), "auth", status);
            }
            Dictionary<string, object> user = Json.Obj(doc, "user");
            if (user == null || Json.Str(user, "role", "") != "admin")
            {
                try { int st; Send("POST", "/auth/api/logout", new Dictionary<string, object>(), out st); } catch { }
                throw new ApiException("需要管理员账号（当前账号不是 admin），操作已拒绝。", "auth", 403);
            }
            CurrentUser = user;
            return user;
        }

        public void Logout()
        {
            try { Request("POST", "/auth/api/logout", new Dictionary<string, object>()); } catch { }
            _cookies = new CookieContainer();
            TargetUserId = 0;
            CurrentUser = null;
        }

        public bool IsAuthenticated()
        {
            Dictionary<string, object> me = Request("GET", "/auth/api/me", null);
            bool ok = Json.Bool(me, "authenticated", false);
            if (ok)
            {
                Dictionary<string, object> u = Json.Obj(me, "user");
                if (u != null) CurrentUser = u;
            }
            return ok;
        }

        public string GetSession()
        {
            try
            {
                CookieCollection cc = _cookies.GetCookies(new Uri(_baseUrl + "/"));
                foreach (Cookie c in cc)
                {
                    if (c.Name == "bd2_admin_sid") return c.Value ?? "";
                }
            }
            catch { }
            return "";
        }

        public void SetSession(string sid)
        {
            if (string.IsNullOrEmpty(sid)) return;
            try
            {
                Uri u = new Uri(_baseUrl);
                Cookie c = new Cookie("bd2_admin_sid", sid, "/", u.Host);
                _cookies.Add(c);
            }
            catch { }
        }

        // ---- 高层 API（字段与 server/admin.py 完全一致） ----
        public List<Dictionary<string, object>> ListUsers()
        {
            Dictionary<string, object> doc = Get("/admin/users");
            return Json.GetObjects(doc, "users");
        }

        public List<Dictionary<string, object>> ListSlots()
        {
            Dictionary<string, object> doc = Get("/admin/slots");
            return Json.GetObjects(doc, "slots");
        }

        public Dictionary<string, object> Summary() { return Get("/admin/summary"); }
        public Dictionary<string, object> State() { return Get("/admin/state"); }

        public List<Dictionary<string, object>> ListBaselines()
        {
            Dictionary<string, object> doc = Get("/admin/baseline/list");
            return Json.GetObjects(doc, "items");
        }

        public Dictionary<string, object> SaveBaseline(string name, string note)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["name"] = name ?? "";
            body["note"] = note ?? "";
            body["include_db"] = true;
            return Post("/admin/baseline/save", body);
        }

        public Dictionary<string, object> SetCurrency(int gold, int freeJewelry, int jewelry, int catalyst, int mileage)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["gold"] = gold;
            body["freeJewelry"] = freeJewelry;
            body["jewelry"] = jewelry;
            body["catalyst"] = catalyst;
            body["mileage"] = mileage;
            return Post("/admin/set_currency", body);
        }

        public Dictionary<string, object> SetLevel(int level)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["level"] = level;
            return Post("/admin/set_level", body);
        }

        public Dictionary<string, object> GrantItem(int itemType, int itemId, int count)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["itemType"] = itemType;
            body["itemId"] = itemId;
            body["count"] = count;
            return Post("/admin/grant_item", body);
        }

        public Dictionary<string, object> UnlockAll()
        {
            return Post("/admin/unlock_all", new Dictionary<string, object>());
        }

        public Dictionary<string, object> SwitchSlot(int slotId)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["id"] = slotId;
            return Post("/admin/slots/switch", body);
        }

        public Dictionary<string, object> RenameSlot(int slotId, string name)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["id"] = slotId;
            body["slot_name"] = name;
            return Post("/admin/slots/rename", body);
        }

        public Dictionary<string, object> ProtectSlot(int slotId, bool protect)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["id"] = slotId;
            body["protected"] = protect;
            return Post("/admin/slots/protect", body);
        }
    }

    internal sealed class UserView
    {
        public int Id;
        public int AccountId;
        public int OwnerIndex;
        public int SlotCount;
        public int CharCount;
        public int Gold;
        public int Diamonds;
        public string Username = "";
        public string DisplayName = "";
        public string Role = "player";
        public string UserId = "";
        public bool ValidSave;

        public bool IsAdmin { get { return Role == "admin"; } }

        public override string ToString()
        {
            string role = IsAdmin ? "管理员" : "玩家";
            string save = ValidSave
                ? ("存档 account " + AccountId + " · " + SlotCount + " 个槽位")
                : "未绑定有效存档";
            return Username + "（" + role + "，" + save + "）";
        }
    }

    internal sealed class SlotView
    {
        public int Id;
        public int SlotNo;
        public int Level;
        public int Gold;
        public int FreeJewelry;
        public int Jewelry;
        public int Catalyst;
        public int Mileage;
        public int Exp;
        public int Characters;
        public int Costumes;
        public int Items;
        public int Equips;
        public int Mails;
        public int PacksUnlocked;
        public int PacksTotal;
        public int HighestClear;
        public bool Protected;
        public bool Active;
        public bool Limited;
        public string Name = "";
        public string Tag = "";
        public string MasterTitle = "";
        public string UserId = "";

        public string TitleText()
        {
            string flags = "";
            if (Active) flags += "  [当前激活]";
            if (Protected) flags += "  [已保护]";
            return "#" + SlotNo + " " + Name + " (id=" + Id + ")" + flags;
        }

        public string SummaryText()
        {
            StringBuilder sb = new StringBuilder();
            sb.AppendLine("槽位: " + TitleText());
            sb.AppendLine("标签: " + (Tag.Length > 0 ? Tag : "-") + " | 游戏 UserId: " + (UserId.Length > 0 ? UserId : "-"));
            if (Limited)
            {
                sb.AppendLine("等级: -（非激活槽位不提供完整摘要）");
            }
            else
            {
                sb.AppendLine("等级: " + Level + "（exp=" + Exp + "） | 最高通关: " + HighestClear);
            }
            sb.AppendLine("金币: " + Gold + " | 免费钻: " + FreeJewelry + (Limited ? "" : (" | 付费钻: " + Jewelry + " | 天赋药: " + Catalyst + " | 里程: " + Mileage)));
            sb.AppendLine("角色: " + Characters + " | 服装: " + Costumes + " | 道具: " + Items + " | 装备: " + Equips + " | 邮件: " + Mails);
            if (!Limited)
            {
                sb.AppendLine("卡带: 已解锁 " + PacksUnlocked + "/" + PacksTotal);
                if (MasterTitle.Length > 0) sb.AppendLine("称号: " + MasterTitle);
            }
            else
            {
                sb.AppendLine("提示: 在线仅当前激活槽位可读取完整摘要；请先「切换为当前槽位」。");
            }
            return sb.ToString().TrimEnd();
        }
    }

    internal sealed class GameSnapshot
    {
        public List<SlotView> Slots = new List<SlotView>();
        public SlotView Active;
        public int ActiveSlotId;
        public Dictionary<string, object> StateRaw = new Dictionary<string, object>();
        public Dictionary<string, object> SummaryRaw = new Dictionary<string, object>();
    }

    /// <summary>把 /admin/slots + /admin/summary + /admin/state 归一化为 UI 模型。</summary>
    internal static class SnapshotBuilder
    {
        public static List<UserView> ParseUsers(List<Dictionary<string, object>> raw)
        {
            List<UserView> list = new List<UserView>();
            if (raw == null) return list;
            foreach (Dictionary<string, object> row in raw)
            {
                if (row == null) continue;
                UserView u = new UserView();
                u.Id = Json.Int(row, "id", 0);
                u.Username = Json.Str(row, "username", "");
                u.DisplayName = Json.Str(row, "display_name", u.Username);
                u.Role = Json.Str(row, "role", "player");
                u.AccountId = Json.Int(row, "account_id", 0);
                u.OwnerIndex = Json.Int(row, "owner_index", 0);
                u.UserId = Json.Str(row, "user_id", "");
                u.SlotCount = Json.Int(row, "slot_count", 0);
                u.CharCount = Json.Int(row, "char_count", 0);
                u.Gold = Json.Int(row, "gold", 0);
                u.Diamonds = Json.Int(row, "diamonds", 0);
                u.ValidSave = u.AccountId > 0 && u.OwnerIndex > 0;
                list.Add(u);
            }
            return list;
        }

        /// <summary>
        /// 默认目标选择（与 CLI 的 _resolve_online_target 一致）：
        /// 1) 有上次记住的目标且仍存在且有效 -> 选它（不覆盖用户曾显式选择 admin 的偏好）；
        /// 2) 恰有 1 个有效的非管理员玩家 -> 选该玩家（避免默认改管理员自己的存档）；
        /// 3) 没有有效玩家 -> 当前登录管理员自己；
        /// 4) 多个有效玩家且无记忆 -> null（要求用户显式选择）。
        /// </summary>
        public static UserView PickDefaultTarget(List<UserView> users, int currentAdminId, string savedUsername)
        {
            if (users == null || users.Count == 0) return null;
            if (!string.IsNullOrEmpty(savedUsername))
            {
                UserView exact = null;
                foreach (UserView u in users)
                {
                    if (u.Username == savedUsername && u.ValidSave) { exact = u; break; }
                }
                if (exact != null) return exact;
                List<UserView> ci = new List<UserView>();
                foreach (UserView u in users)
                {
                    if (u.ValidSave && string.Equals(u.Username, savedUsername, StringComparison.OrdinalIgnoreCase)) ci.Add(u);
                }
                if (ci.Count == 1) return ci[0];
            }
            List<UserView> players = new List<UserView>();
            foreach (UserView u in users)
            {
                if (!u.IsAdmin && u.ValidSave) players.Add(u);
            }
            if (players.Count == 1) return players[0];
            if (players.Count > 1) return null;
            foreach (UserView u in users)
            {
                if (u.Id == currentAdminId && u.ValidSave) return u;
            }
            foreach (UserView u in users)
            {
                if (u.IsAdmin && u.ValidSave) return u;
            }
            return null;
        }

        private static void FillActive(SlotView sv, Dictionary<string, object> sSlot, Dictionary<string, object> sUser,
                                       Dictionary<string, object> sCounts, Dictionary<string, object> rawAcct,
                                       Dictionary<string, object> prof, Dictionary<string, object> stateRaw)
        {
            sv.Active = true;
            sv.Limited = false;
            sv.Level = Json.Int(sUser, "Level", 1);
            sv.Gold = Json.Int(sUser, "Gold", Json.Int(prof, "gold", 0));
            sv.FreeJewelry = Json.Int(sUser, "FreeJewelry", Json.Int(prof, "free_jewelry", 0));
            sv.Jewelry = Json.Int(prof, "jewelry", 0);
            sv.Catalyst = Json.Int(prof, "catalyst", 0);
            sv.Mileage = Json.Int(prof, "mileage", 0);
            sv.Exp = Json.Int(prof, "exp", 0);

            List<Dictionary<string, object>> chars = Json.GetObjects(stateRaw, "characters");
            List<Dictionary<string, object>> costumes = Json.GetObjects(stateRaw, "costumes");
            List<Dictionary<string, object>> items = Json.GetObjects(stateRaw, "items");
            List<Dictionary<string, object>> equips = Json.GetObjects(stateRaw, "equips");
            List<Dictionary<string, object>> mails = Json.GetObjects(stateRaw, "mails");
            List<Dictionary<string, object>> packs = Json.GetObjects(stateRaw, "packs");
            sv.Characters = Json.Has(stateRaw, "characters") ? chars.Count : Json.Int(sCounts, "characters", 0);
            sv.Costumes = Json.Has(stateRaw, "costumes") ? costumes.Count : Json.Int(sCounts, "costumes", 0);
            sv.Items = Json.Has(stateRaw, "items") ? items.Count : Json.Int(sCounts, "items", 0);
            sv.Equips = Json.Has(stateRaw, "equips") ? equips.Count : Json.Int(sCounts, "equips", 0);
            sv.Mails = Json.Has(stateRaw, "mails") ? mails.Count : Json.Int(sCounts, "mails", 0);
            int unlocked = 0;
            int highest = 0;
            foreach (Dictionary<string, object> p in packs)
            {
                if (Json.Bool(p, "is_buy", false)) unlocked++;
                int cq = Json.Int(p, "clear_quest_count", 0);
                if (cq > highest) highest = cq;
            }
            sv.PacksTotal = packs.Count;
            sv.PacksUnlocked = unlocked;
            sv.HighestClear = highest;

            if (sv.Name.Length == 0) sv.Name = Json.Str(sSlot, "slot_name", "");
            if (sv.Name.Length == 0) sv.Name = Json.Str(rawAcct, "slot_name", "存档");
            if (sv.SlotNo == 0) sv.SlotNo = Json.Int(sSlot, "slot_no", 0);
            if (sv.MasterTitle.Length == 0)
                sv.MasterTitle = Json.Str(sUser, "MasterTitle", Json.Str(prof, "master_title_name", ""));
            if (Json.Has(sSlot, "is_protected")) sv.Protected = Json.Bool(sSlot, "is_protected", sv.Protected);
            if (sv.UserId.Length == 0) sv.UserId = Json.Str(sUser, "UserId", Json.Str(rawAcct, "user_id", ""));
        }

        public static GameSnapshot Build(List<Dictionary<string, object>> slotsRaw, Dictionary<string, object> summaryRaw,
                                         Dictionary<string, object> stateRaw)
        {
            GameSnapshot snap = new GameSnapshot();
            if (summaryRaw == null) summaryRaw = new Dictionary<string, object>();
            if (stateRaw == null) stateRaw = new Dictionary<string, object>();
            snap.StateRaw = stateRaw;
            snap.SummaryRaw = summaryRaw;
            Dictionary<string, object> sSlot = Json.Obj(summaryRaw, "slot") ?? new Dictionary<string, object>();
            Dictionary<string, object> sUser = Json.Obj(summaryRaw, "user") ?? new Dictionary<string, object>();
            Dictionary<string, object> sCounts = Json.Obj(summaryRaw, "counts") ?? new Dictionary<string, object>();
            Dictionary<string, object> rawAcct = Json.Obj(stateRaw, "slot") ?? new Dictionary<string, object>();
            Dictionary<string, object> prof = Json.Obj(stateRaw, "profile") ?? new Dictionary<string, object>();
            int activeId = Json.Int(sSlot, "id", 0);
            snap.ActiveSlotId = activeId;
            if (slotsRaw == null) slotsRaw = new List<Dictionary<string, object>>();
            foreach (Dictionary<string, object> row in slotsRaw)
            {
                if (row == null) continue;
                SlotView sv = new SlotView();
                sv.Id = Json.Int(row, "id", 0);
                sv.SlotNo = Json.Int(row, "slot_no", 0);
                sv.Name = Json.Str(row, "slot_name", "");
                sv.Tag = Json.Str(row, "slot_tag", "main");
                sv.Protected = Json.Bool(row, "is_protected", false);
                sv.UserId = Json.Str(row, "user_id", "");
                sv.MasterTitle = Json.Str(row, "master_title_name", "");
                sv.Active = sv.Id == activeId;
                sv.Limited = !sv.Active;
                Dictionary<string, object> c = Json.Obj(row, "counts") ?? new Dictionary<string, object>();
                sv.Gold = Json.Int(c, "gold", 0);
                sv.FreeJewelry = Json.Int(c, "free_jewelry", 0);
                sv.Characters = Json.Int(c, "characters", 0);
                sv.Costumes = Json.Int(c, "costumes", 0);
                sv.Items = Json.Int(c, "items", 0);
                sv.Equips = Json.Int(c, "equips", 0);
                sv.Mails = Json.Int(c, "mails", 0);
                if (sv.Active) FillActive(sv, sSlot, sUser, sCounts, rawAcct, prof, stateRaw);
                snap.Slots.Add(sv);
            }
            SlotView active = null;
            foreach (SlotView sv in snap.Slots)
            {
                if (sv.Id == activeId) { active = sv; break; }
            }
            if (active == null && activeId > 0)
            {
                // 极端兜底：/admin/slots 未包含当前激活槽位时，仍从 summary + state 构建完整 active。
                active = new SlotView();
                active.Id = activeId;
                active.SlotNo = Json.Int(sSlot, "slot_no", 0);
                active.Name = Json.Str(sSlot, "slot_name", "");
                active.Tag = Json.Str(sSlot, "slot_tag", "main");
                active.Protected = Json.Bool(sSlot, "is_protected", false);
                active.UserId = Json.Str(rawAcct, "user_id", "");
                FillActive(active, sSlot, sUser, sCounts, rawAcct, prof, stateRaw);
                snap.Slots.Insert(0, active);
            }
            snap.Active = active;
            return snap;
        }

        public static SlotView FindSlot(GameSnapshot snap, int slotId)
        {
            if (snap == null || snap.Slots == null) return null;
            foreach (SlotView s in snap.Slots)
            {
                if (s.Id == slotId) return s;
            }
            return null;
        }

        public static int ItemTotal(GameSnapshot snap, int itemType, int itemId)
        {
            if (snap == null || snap.StateRaw == null) return 0;
            List<Dictionary<string, object>> items = Json.GetObjects(snap.StateRaw, "items");
            int total = 0;
            foreach (Dictionary<string, object> it in items)
            {
                if (Json.Int(it, "Type", 0) == itemType && Json.Int(it, "Id", 0) == itemId)
                    total += Json.Int(it, "Count", 0);
            }
            return total;
        }
    }
}

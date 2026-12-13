import { useCallback, useEffect, useMemo, useState } from "react";
import { Box, Tab, Tabs, Typography } from "@mui/material";
import DashboardIcon from "@mui/icons-material/Dashboard";
import FactCheckIcon from "@mui/icons-material/FactCheck";
import LocalShippingIcon from "@mui/icons-material/LocalShipping";
import ReceiptLongIcon from "@mui/icons-material/ReceiptLong";
import SettingsIcon from "@mui/icons-material/Settings";
import { authLogout, clearAuthSession, getInventoryBootstrap, getInventoryBagPrice, getInventoryOrders } from "../api";
import DashboardTab from "../components/inventory/DashboardTab";
import StockCheckTab from "../components/inventory/StockCheckTab";
import PurchaseOrdersTab from "../components/inventory/OrdersTab";
import InvoicesTab, { RinseSharedView } from "../components/inventory/InvoicesTab";
import SettingsTab from "../components/inventory/SettingsTab";
import { LoadingBlock, StatusAlert } from "../components/inventory/InventoryShared";
import OpsFloorStockFlow from "../opsMobile/OpsFloorStockFlow";
import { INV_NAV_SX } from "../utils/inventoryHelpers";
import { isFloorInventoryWorkflow } from "../utils/inventoryFloorHelpers";
import { canAccessInventoryTab, canShareInvoicesWithRinse, getInventoryRoleTier } from "../utils/inventoryRoleHelpers";
import { useI18n } from "../i18n/I18nContext";
import { invCopy } from "../components/inventory/inventoryCopy";
import { useAuth } from "../context/AuthContext";
import {
  clearPinHubSession,
  loadPinHubAppSession,
} from "../utils/pinHubSession";

const ALL_TABS = [
  { key: "dashboard", labelKey: "dashboard", icon: DashboardIcon },
  { key: "check", labelKey: "check", icon: FactCheckIcon },
  { key: "orders", labelKey: "purchases", icon: LocalShippingIcon },
  { key: "invoices", labelKey: "invoices", icon: ReceiptLongIcon },
  { key: "settings", labelKey: "settings", icon: SettingsIcon },
  { key: "rinse", labelKey: "shared", icon: ReceiptLongIcon },
];

export default function InventoryPage({ user, onPinHubDone }) {
  const { hasPerm } = useAuth();
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const pinHubApp = useMemo(() => loadPinHubAppSession(), []);
  const floorWorkflow = useMemo(
    () => isFloorInventoryWorkflow({ pinHubApp }),
    [pinHubApp],
  );
  const roleTier = useMemo(() => getInventoryRoleTier(user), [user]);
  const visibleTabs = useMemo(
    () => ALL_TABS.filter((t) => canAccessInventoryTab(roleTier, t.key, hasPerm)),
    [roleTier, hasPerm],
  );

  const [tabKey, setTabKey] = useState("dashboard");
  const [checkType, setCheckType] = useState("FULL");
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState({ type: "", text: "" });

  const [items, setItems] = useState([]);
  const [categories, setCategories] = useState([]);
  const [vendors, setVendors] = useState([]);
  const [suggestions, setSuggestions] = useState([]);
  const [latestCheck, setLatestCheck] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [bagPrice, setBagPrice] = useState(10);
  const [varianceThreshold, setVarianceThreshold] = useState(5);

  const load = useCallback(async () => {
    if (roleTier === "rinse") {
      setLoading(false);
      return;
    }
    try {
      setLoading(true);
      const [bootRes, priceRes] = await Promise.all([
        getInventoryBootstrap(),
        getInventoryBagPrice().catch(() => ({ data: { bag_default_price: 10 } })),
      ]);
      const boot = bootRes?.data || {};
      setItems(boot.items || []);
      setCategories(boot.categories || []);
      setLatestCheck(boot.latest_check);
      setDashboard(boot.dashboard);
      setSuggestions(
        boot.dashboard?.low_stock?.length
          ? boot.dashboard.low_stock.map((r) => ({
              ...r,
              id: r.id,
              name: r.name,
              suggested_qty: r.suggested_qty,
            }))
          : [],
      );
      setVarianceThreshold(boot.dashboard?.kpis?.variance_threshold ?? 5);
      setBagPrice(Number(priceRes?.data?.bag_default_price || 0));
      if (roleTier !== "floor" && roleTier !== "rinse" && !floorWorkflow) {
        const { getInventoryVendors, getInventoryReorderSuggestions } = await import("../api");
        const [vRes, sRes] = await Promise.all([
          getInventoryVendors({ with_stats: roleTier === "admin" ? "1" : "0" }).catch(() => ({ data: [] })),
          getInventoryReorderSuggestions().catch(() => ({ data: [] })),
        ]);
        setVendors(vRes?.data || []);
        setSuggestions(sRes?.data || []);
        const ordersRes = await getInventoryOrders().catch(() => ({ data: [] }));
        setOrders(ordersRes?.data || []);
      }
    } catch (e) {
      console.error(e);
      setMessage({ type: "error", text: copy.loadFailed });
    } finally {
      setLoading(false);
    }
  }, [roleTier, floorWorkflow]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (floorWorkflow) return;
    if (!visibleTabs.some((t) => t.key === tabKey)) {
      setTabKey(visibleTabs[0]?.key || "dashboard");
    }
  }, [visibleTabs, tabKey, floorWorkflow]);

  const handleMessage = (msg) => {
    setMessage(msg);
    if (msg?.type === "success") setTimeout(() => setMessage({ type: "", text: "" }), 4000);
  };

  const clearWashproSession = async () => {
    try {
      await authLogout();
    } catch {
      /* ignore */
    }
    clearAuthSession();
    try {
      localStorage.removeItem("ta_token");
    } catch {
      /* ignore */
    }
    onPinHubDone?.();
  };

  /**
   * Back / Done — leave inventory Washpro session, keep PIN hub unlock.
   * Keep pin-hub *app* session until App.jsx sees !user on /inventory and
   * Navigates to /pin (clearing app session there). Clearing app session first
   * races the global auth gate and incorrectly sends employees to /login.
   */
  const returnToPinMenu = async () => {
    await clearWashproSession();
  };

  /**
   * Lock — clear hub unlock; App.jsx redirects to /pin when Washpro user clears
   * while the inventory pin-hub app session is still active.
   */
  const lockToPinEntry = async () => {
    clearPinHubSession();
    await clearWashproSession();
  };

  const tabIndex = Math.max(0, visibleTabs.findIndex((t) => t.key === tabKey));

  if (loading && !dashboard && !items.length) {
    return (
      <Box className="page" sx={{ width: "100%", px: { xs: 1.5, md: 3 } }}>
        <LoadingBlock />
      </Box>
    );
  }

  if (floorWorkflow) {
    return (
      <OpsFloorStockFlow
        user={user}
        items={items}
        categories={categories}
        varianceThreshold={varianceThreshold}
        onRefresh={load}
        onBack={returnToPinMenu}
        onDone={returnToPinMenu}
        onLock={lockToPinEntry}
      />
    );
  }

  return (
    <Box className="page" sx={{ width: "100%", maxWidth: "100%", px: { xs: 1.5, md: 3 }, pb: { xs: 2, md: 3 }, boxSizing: "border-box" }}>
      <Typography variant="h5" fontWeight={800} sx={{ mb: 0.5, fontSize: { xs: "1.35rem", sm: "1.5rem" } }}>
        {copy.title || "Inventory"}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        {copy.subtitle}
      </Typography>

      <StatusAlert message={message} onClose={() => setMessage({ type: "", text: "" })} />

      <Box sx={INV_NAV_SX}>
        <Tabs
          value={tabIndex}
          onChange={(_, v) => setTabKey(visibleTabs[v]?.key || "dashboard")}
          variant="scrollable"
          scrollButtons="auto"
          allowScrollButtonsMobile
          sx={{
            minHeight: 52,
            "& .MuiTab-root": {
              minHeight: 52,
              minWidth: "auto",
              px: { xs: 1.25, sm: 2 },
              fontSize: { xs: "0.72rem", sm: "0.875rem" },
            },
          }}
        >
          {visibleTabs.map((t) => {
            const Icon = t.icon;
            return (
              <Tab
                key={t.key}
                icon={<Icon sx={{ fontSize: { xs: 18, sm: 20 } }} />}
                iconPosition="start"
                label={copy[t.labelKey] || t.labelKey}
              />
            );
          })}
        </Tabs>
      </Box>

      {tabKey === "dashboard" ? (
        <DashboardTab
          dashboard={dashboard}
          items={items}
          suggestions={suggestions}
          orders={orders}
          latestCheck={latestCheck}
          loading={loading}
          onRefresh={load}
          onOpenCheck={(type) => {
            setCheckType(type || "FULL");
            setTabKey("check");
          }}
          onOpenOrders={() => setTabKey("orders")}
          onOpenInvoices={() => setTabKey("invoices")}
          allowPurchases={canAccessInventoryTab(roleTier, "orders", hasPerm)}
          allowInvoices={canAccessInventoryTab(roleTier, "invoices", hasPerm)}
        />
      ) : null}

      {tabKey === "check" ? (
        <StockCheckTab
          user={user}
          items={items}
          categories={categories}
          latestCheck={latestCheck}
          varianceThreshold={varianceThreshold}
          onRefresh={load}
          onMessage={handleMessage}
          onGoDashboard={() => setTabKey("dashboard")}
          initialType={checkType}
          canConfigure={canAccessInventoryTab(roleTier, "settings", hasPerm)}
        />
      ) : null}

      {tabKey === "orders" ? (
        <PurchaseOrdersTab
          suggestions={suggestions}
          vendors={vendors}
          categories={categories}
          items={items}
          onRefresh={load}
          onMessage={handleMessage}
        />
      ) : null}

      {tabKey === "invoices" ? (
        <InvoicesTab
          onMessage={handleMessage}
          canShare={canShareInvoicesWithRinse(hasPerm, user?.organization_slug)}
          shareNote={String(user?.organization_slug || "").toLowerCase() === "washpro" ? copy.errWashproShare : copy.shareClosed}
        />
      ) : null}

      {tabKey === "rinse" ? <RinseSharedView /> : null}

      {tabKey === "settings" ? (
        <SettingsTab
          user={user}
          items={items}
          categories={categories}
          vendors={vendors}
          bagPrice={bagPrice}
          varianceThreshold={varianceThreshold}
          roleTier={roleTier}
          hasPerm={hasPerm}
          onRefresh={load}
          onMessage={handleMessage}
        />
      ) : null}
    </Box>
  );
}

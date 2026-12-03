import { Link, useLocation } from 'react-router-dom'
import { Home, LogOut, Moon, Sun, Heart, Shield, BookOpen, Calculator, Users, Menu, X, Calendar, ChevronLeft, ChevronRight, HelpCircle, UserCircle, Zap, TrendingUp, Trash2, Scale, ChevronDown, Euro, Activity, Database, Radio, ExternalLink, SlidersHorizontal } from 'lucide-react'
import { useAuth } from '@/hooks/useAuth'
import { useAppMode } from '@/hooks/useAppMode'
import { usePermissions } from '@/hooks/usePermissions'
import { useThemeStore } from '@/stores/themeStore'
import { useState, useEffect } from 'react'
import { toast } from '@/stores/notificationStore'
import AdminTabs from './AdminTabs'
import ApiDocsTabs from './ApiDocsTabs'
import ConsumptionTabs from './ConsumptionTabs'
import ContributeTabs from './ContributeTabs'
import DonationModal from './DonationModal'
import PageHeader from './PageHeader'
import { PageTransition } from './PageTransition'
import { SEO } from './SEO'
import { useSEO } from '@/hooks/useSEO'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { adminApi } from '@/api/admin'
import { energyApi } from '@/api/energy'
import { infoApi } from '@/api/info'

export default function Layout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth()
  const { canAccessAdmin, hasPermission } = usePermissions()
  const { isClientMode, isServerMode } = useAppMode()
  const { isDark, toggleTheme } = useThemeStore()
  const location = useLocation()
  const seoProps = useSEO()
  const isAdminLogsPage = location.pathname === '/admin/logs'
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    const saved = localStorage.getItem('sidebarCollapsed')
    return saved ? JSON.parse(saved) : false
  })
  const [isClearingCache, setIsClearingCache] = useState(false)
  // Ouvert d'office sur les pages Consommation, replié ailleurs ; le clic sur « Consommation » bascule (MED-157)
  const [consumptionMenuOpen, setConsumptionMenuOpen] = useState(() => location.pathname.startsWith('/consumption'))
  const [adminMenuOpen, setAdminMenuOpen] = useState(false)
  const [showDonationModal, setShowDonationModal] = useState(false)
  const queryClient = useQueryClient()

  // Fetch unread contributions count for regular users (server mode only)
  const { data: unreadContributionsData } = useQuery({
    queryKey: ['unread-contributions-count'],
    queryFn: async () => {
      const response = await energyApi.getUnreadContributionsCount()
      return response.data as { unread_count: number }
    },
    enabled: isServerMode && !!user,
    refetchInterval: 30000, // Refresh every 30 seconds
    staleTime: 0,
  })

  // Fetch pending contributions count for admins (server mode only)
  const { data: adminStatsData } = useQuery({
    queryKey: ['admin-contribution-stats'],
    queryFn: async () => {
      const response = await energyApi.getContributionStats()
      return response.data as { pending_count: number, approved_this_month: number, rejected_count: number, approved_count: number }
    },
    enabled: isServerMode && !!user && canAccessAdmin(),
    refetchInterval: 30000,
    staleTime: 0,
  })

  // Fetch backend version (only for admins in server mode)
  const { data: backendInfo } = useQuery({
    queryKey: ['backend-info'],
    queryFn: () => infoApi.getInfo(),
    enabled: isServerMode && !!user && canAccessAdmin(),
    staleTime: 60000, // Cache for 1 minute
  })

  const unreadContributionsCount = unreadContributionsData?.unread_count || 0
  const pendingContributionsCount = adminStatsData?.pending_count || 0

  // Persist sidebar state to localStorage
  useEffect(() => {
    localStorage.setItem('sidebarCollapsed', JSON.stringify(sidebarCollapsed))
  }, [sidebarCollapsed])

  // Lock body scroll while the mobile menu is open (prevents background page from scrolling)
  useEffect(() => {
    if (!mobileMenuOpen) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previousOverflow
    }
  }, [mobileMenuOpen])

  // Close the mobile menu on route change
  useEffect(() => {
    setMobileMenuOpen(false)
  }, [location.pathname])

  // Auto-open submenus when on relevant pages. Consumption also closes when leaving its pages (MED-157).
  useEffect(() => {
    setConsumptionMenuOpen(location.pathname.startsWith('/consumption'))
    if (location.pathname.startsWith('/admin')) {
      setAdminMenuOpen(true)
    }
  }, [location.pathname])

  // Menu items - differ based on app mode
  // serverOnly: true = visible uniquement en mode serveur
  const menuItems = [
    { to: '/dashboard', icon: Home, label: 'Tableau de bord' },
    { to: '/production', icon: Sun, label: 'Production' },
    { to: '/balance', icon: Scale, label: 'Bilan' },
    { to: '/simulator', icon: Calculator, label: 'Simulateur', serverOnly: true },
    { to: '/contribute', icon: Users, label: 'Contribuer', serverOnly: true, hasBadge: true },
    { to: '/tempo', icon: Calendar, label: 'Tempo' },
    { to: '/ecowatt', icon: Zap, label: 'EcoWatt' },
    { to: '/france', icon: Activity, label: 'France' },
  ]

  // Consumption submenu items
  const consumptionSubItems = [
    { to: '/consumption_kwh', icon: TrendingUp, label: 'En kWh' },
    { to: '/consumption_euro', icon: Euro, label: 'En €' },
  ]

  // Admin submenu items
  const adminSubItems = [
    { to: '/admin', label: 'Tableau de bord' },
    { to: '/admin/users', label: 'Utilisateurs' },
    { to: '/admin/rte', label: 'API RTE' },
    { to: '/admin/tempo', label: 'Tempo' },
    { to: '/admin/ecowatt', label: 'EcoWatt' },
    { to: '/admin/contributions', label: 'Contributions', badgeCount: pendingContributionsCount },
    { to: '/admin/offers', label: 'Offres' },
    { to: '/admin/roles', label: 'Rôles' },
    { to: '/admin/logs', label: 'Logs' },
  ]

  // Barre réduite : une seule icône Administration, sans flyout (MED-157). Elle vise le tableau de bord
  // si le rôle y a droit (route /admin = admin_dashboard), sinon la première page admin permise
  // (mêmes permissions que les routes de App.tsx), pour qu'un modérateur sans admin_dashboard ne tombe pas sur /forbidden.
  const adminCollapsedTarget = (() => {
    const guarded: Array<[string, string]> = [
      ['/admin', 'admin_dashboard'],
      ['/admin/users', 'users'],
      ['/admin/contributions', 'contributions'],
      ['/admin/offers', 'offers'],
      ['/admin/roles', 'roles'],
    ]
    return guarded.find(([, resource]) => hasPermission(resource))?.[0] ?? '/admin/tempo'
  })()

  // Application versions
  const frontendVersion = __APP_VERSION__
  const backendVersion = backendInfo?.version

  // Check if we're on a consumption page (for active state and tabs)
  const isConsumptionPage = location.pathname.startsWith('/consumption')

  // Clear cache function (admin only)
  const handleClearCache = async () => {
    if (!user?.is_admin) {
      toast.error('Accès non autorisé')
      return
    }

    const confirmClear = window.confirm(
      'Êtes-vous sûr de vouloir vider tout le cache (Navigateur + Redis) ?\n\n' +
      'Cette action supprimera toutes les données en cache pour TOUS les utilisateurs et ne peut pas être annulée.'
    )

    if (!confirmClear) return

    setIsClearingCache(true)

    try {
      // 1. Clear React Query cache
      queryClient.removeQueries({ queryKey: ['consumptionDetail'] })
      queryClient.removeQueries({ queryKey: ['consumption'] })
      queryClient.removeQueries({ queryKey: ['maxPower'] })

      // 2. Clear localStorage
      const keysToRemove: string[] = []
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i)
        if (key && (
          key.includes('consumptionDetail') ||
          key.includes('consumption') ||
          key.includes('maxPower') ||
          key.includes('REACT_QUERY_OFFLINE_CACHE')
        )) {
          keysToRemove.push(key)
        }
      }
      keysToRemove.forEach(key => localStorage.removeItem(key))

      // 3. Clear IndexedDB
      const databases = await indexedDB.databases()
      for (const db of databases) {
        if (db.name?.includes('react-query') || db.name?.includes('myelectricaldata')) {
          indexedDB.deleteDatabase(db.name)
        }
      }

      // 4. Clear Redis cache via API (for all users)
      const response = await adminApi.clearAllConsumptionCache()
      if (!response.success) {
        const errorMessage = typeof response.error === 'string' ? response.error : 'Échec du vidage du cache Redis'
        throw new Error(errorMessage)
      }

      toast.success('Cache vidé avec succès (Navigateur + Redis)')

    } catch (error) {
      console.error('Error clearing cache:', error)
      toast.error('Erreur lors du vidage du cache')
    } finally {
      setIsClearingCache(false)
    }
  }

  // Add click handler to dismiss toasts on click
  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      const target = e.target as HTMLElement

      // Try multiple selectors to find the toast element
      const isToast = target.closest('[role="status"]') ||
                     target.closest('[data-sonner-toast]') ||
                     target.closest('div[style*="gradient"]')

      if (isToast) {
        toast.clearAll()
      }
    }

    // Attach to document body
    document.body.addEventListener('click', handleClick, { capture: true })

    return () => {
      document.body.removeEventListener('click', handleClick, { capture: true })
    }
  }, [])

  return (
    <div className="min-h-screen flex">
      {/* Dynamic SEO meta tags */}
      <SEO {...seoProps} />

      {/* Sidebar - Desktop */}
      <aside className={`hidden md:flex flex-col bg-white dark:bg-gray-800 border-r border-gray-300 dark:border-gray-700 transition-all duration-300 fixed left-0 top-0 h-screen z-40 ${sidebarCollapsed ? 'w-16' : 'w-56'}`}>
        {/* Logo */}
        <div className="h-16 flex items-center justify-center border-b border-gray-300 dark:border-gray-700">
          <Link to="/" className="flex items-center">
            {!sidebarCollapsed ? (
              <img src={isDark ? "/logo-full-white.png" : "/logo-full-black.png"} alt="MyElectricalData" className="h-10 w-auto" />
            ) : (
              <img src="/logo.png" alt="MyElectricalData" className="h-8 w-8" />
            )}
          </Link>
        </div>

        {/* Toggle Button - Floating on the edge */}
        <button
          onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
          className={`absolute top-[65px] -right-4 z-50 p-2 rounded-full bg-white dark:bg-gray-800 border border-gray-300 dark:border-gray-700 shadow-lg hover:shadow-xl transition-all hover:scale-110`}
          aria-label={sidebarCollapsed ? 'Agrandir le menu' : 'Réduire le menu'}
        >
          {sidebarCollapsed ? <ChevronRight size={18} /> : <ChevronLeft size={18} />}
        </button>

        {/* Navigation */}
        <nav className="flex-1 overflow-y-auto py-4">
          <div className="space-y-1 px-2">
            {/* Dashboard */}
            <Link
              to="/dashboard"
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/dashboard'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
              title={sidebarCollapsed ? 'Tableau de bord' : ''}
            >
              <Home size={20} className="flex-shrink-0" />
              {!sidebarCollapsed && <span className="font-medium">Tableau de bord</span>}
            </Link>

            {/* Consumption: expanded = toggle button + inline submenu; collapsed = the two
                sub-pages as direct icons. No absolute flyout: the nav is overflow-y-auto, which
                forces overflow-x too, so a flyout gets clipped and adds a horizontal scrollbar (MED-157). */}
            {sidebarCollapsed ? (
              <div className="space-y-1" data-tour="nav-consumption">
                {consumptionSubItems.map((subItem) => (
                  <Link
                    key={subItem.to}
                    to={subItem.to}
                    className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                      location.pathname === subItem.to
                        ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                    title={subItem.label}
                    aria-label={subItem.label}
                  >
                    <subItem.icon size={20} className="flex-shrink-0" />
                  </Link>
                ))}
              </div>
            ) : (
              <div>
                <button
                  type="button"
                  onClick={() => setConsumptionMenuOpen(!consumptionMenuOpen)}
                  aria-expanded={consumptionMenuOpen}
                  data-tour="nav-consumption"
                  className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors text-left ${
                    isConsumptionPage
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                >
                  <TrendingUp size={20} className="flex-shrink-0" />
                  <span className="font-medium flex-1">Consommation</span>
                  <ChevronDown
                    size={16}
                    className={`flex-shrink-0 transition-transform duration-200 ${consumptionMenuOpen ? 'rotate-180' : ''}`}
                  />
                </button>
                {consumptionMenuOpen && (
                  <div className="ml-4 mt-1 space-y-1">
                    {consumptionSubItems.map((subItem) => (
                      <Link
                        key={subItem.to}
                        to={subItem.to}
                        className={`flex items-center gap-3 px-3 py-2 rounded-md transition-colors ${
                          location.pathname === subItem.to
                            ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                            : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                        }`}
                      >
                        <subItem.icon size={16} className="flex-shrink-0" />
                        <span className="font-medium text-sm">{subItem.label}</span>
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Other menu items */}
            {menuItems
              .filter(item => item.to !== '/dashboard')
              .filter(item => !item.serverOnly || isServerMode)
              .map((item) => {
                const isActive = item.to === '/contribute'
                  ? location.pathname.startsWith('/contribute')
                  : location.pathname === item.to
                const showBadge = item.hasBadge && unreadContributionsCount > 0
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors relative ${
                      isActive
                        ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                    title={sidebarCollapsed ? item.label : ''}
                    data-tour={item.to === '/simulator' ? 'nav-simulator' : item.to === '/contribute' ? 'nav-contribute' : undefined}
                  >
                    <div className="relative">
                      <item.icon size={20} className="flex-shrink-0" />
                      {showBadge && sidebarCollapsed && (
                        <span className="absolute -top-1 -right-1 flex h-4 w-4 items-center justify-center rounded-full bg-orange-500 text-[10px] font-bold text-white">
                          {unreadContributionsCount > 9 ? '9+' : unreadContributionsCount}
                        </span>
                      )}
                    </div>
                    {!sidebarCollapsed && (
                      <>
                        <span className="font-medium">{item.label}</span>
                        {showBadge && (
                          <span className="ml-auto flex h-5 min-w-[20px] items-center justify-center rounded-full bg-orange-500 px-1.5 text-xs font-bold text-white">
                            {unreadContributionsCount > 99 ? '99+' : unreadContributionsCount}
                          </span>
                        )}
                      </>
                    )}
                  </Link>
                )
              })}

            {/* Admin Link - Server mode only */}
            {isServerMode && canAccessAdmin() && (
              <>
                <div className="border-t border-gray-300 dark:border-gray-600 my-2" />
                <div className="relative">
                  <div
                    className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                      location.pathname.startsWith('/admin')
                        ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                  >
                    <Link
                      to={sidebarCollapsed ? adminCollapsedTarget : '/admin'}
                      className="flex items-center gap-3 flex-1"
                      title={sidebarCollapsed ? 'Administration' : ''}
                      aria-label={sidebarCollapsed ? 'Administration' : undefined}
                    >
                      <Shield size={20} className="flex-shrink-0" />
                      {!sidebarCollapsed && <span className="font-medium">Administration</span>}
                    </Link>
                    {!sidebarCollapsed && (
                      <button
                        onClick={() => setAdminMenuOpen(!adminMenuOpen)}
                        className="p-1 hover:bg-gray-200 dark:hover:bg-gray-600 rounded transition-colors"
                        aria-label="Ouvrir le sous-menu"
                      >
                        <ChevronDown
                          size={16}
                          className={`transition-transform duration-200 ${adminMenuOpen ? 'rotate-180' : ''}`}
                        />
                      </button>
                    )}
                  </div>
                  {/* Submenu, expanded sidebar only: collapsed, the icon leads to /admin whose AdminTabs
                      list every admin page (an absolute flyout would be clipped by the nav, MED-157) */}
                  {adminMenuOpen && !sidebarCollapsed && (
                    <div className="ml-4 mt-1 space-y-1">
                      {adminSubItems.map((subItem) => (
                        <Link
                          key={subItem.to}
                          to={subItem.to}
                          className={`flex items-center justify-between px-3 py-2 rounded-md transition-colors ${
                            location.pathname === subItem.to
                              ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                              : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                          }`}
                        >
                          <span className="font-medium text-sm">{subItem.label}</span>
                          {subItem.badgeCount && subItem.badgeCount > 0 && (
                            <span className="flex h-5 min-w-[20px] items-center justify-center rounded-full bg-orange-500 px-1.5 text-xs font-bold text-white">
                              {subItem.badgeCount > 99 ? '99+' : subItem.badgeCount}
                            </span>
                          )}
                        </Link>
                      ))}
                      {/* Version display */}
                      <div className="border-t border-gray-200 dark:border-gray-600 mt-1 pt-1 px-3 py-1.5 space-y-0.5">
                        <div className="text-xs text-gray-500 dark:text-gray-400">
                          <span className="text-gray-400 dark:text-gray-500">Front:</span> v{frontendVersion}
                        </div>
                        {backendVersion && (
                          <div className="text-xs text-gray-500 dark:text-gray-400">
                            <span className="text-gray-400 dark:text-gray-500">Back:</span> v{backendVersion}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* Clear Cache Button (Admin only) */}
                <button
                  onClick={handleClearCache}
                  disabled={isClearingCache}
                  className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-red-50 dark:hover:bg-red-900/20 text-red-600 dark:text-red-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                  title={sidebarCollapsed ? 'Vider le cache' : ''}
                >
                  <Trash2 size={20} className="flex-shrink-0" />
                  {!sidebarCollapsed && <span className="font-medium">Vider le cache</span>}
                </button>
              </>
            )}

            {/* Export Links - Client mode only */}
            {isClientMode && (
              <>
                <div className="border-t border-gray-300 dark:border-gray-600 my-2" />
                <Link
                  to="/home-assistant"
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/home-assistant'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                  title={sidebarCollapsed ? 'Home Assistant' : ''}
                >
                  <Home size={20} className="flex-shrink-0" />
                  {!sidebarCollapsed && <span className="font-medium">Home Assistant</span>}
                </Link>
                <Link
                  to="/mqtt"
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/mqtt'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                  title={sidebarCollapsed ? 'MQTT' : ''}
                >
                  <Radio size={20} className="flex-shrink-0" />
                  {!sidebarCollapsed && <span className="font-medium">MQTT</span>}
                </Link>
                <Link
                  to="/victoriametrics"
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/victoriametrics'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                  title={sidebarCollapsed ? 'VictoriaMetrics' : ''}
                >
                  <Database size={20} className="flex-shrink-0" />
                  {!sidebarCollapsed && <span className="font-medium">VictoriaMetrics</span>}
                </Link>
              </>
            )}
          </div>
        </nav>

        {/* Bottom Actions */}
        <div className="border-t border-gray-300 dark:border-gray-700 p-2 space-y-1">
          {/* Donation Button - Server mode only */}
          {isServerMode && (
            <button
              onClick={() => setShowDonationModal(true)}
              className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-md bg-gradient-to-r from-pink-500 to-rose-500 hover:from-pink-600 hover:to-rose-600 text-white transition-all ${sidebarCollapsed ? 'justify-center' : ''}`}
              title={sidebarCollapsed ? 'Faire un don' : ''}
            >
              <Heart size={20} className="flex-shrink-0 fill-current" />
              {!sidebarCollapsed && <span className="font-medium">Faire un don</span>}
            </button>
          )}

          {/* FAQ and Documentation - separator only in server mode */}
          <div className={isServerMode ? 'border-t border-gray-300 dark:border-gray-600 pt-1 mt-1' : ''}>
            <Link
              to="/faq"
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/faq'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
              title={sidebarCollapsed ? 'FAQ Enedis' : ''}
            >
              <HelpCircle size={20} className="flex-shrink-0" />
              {!sidebarCollapsed && <span className="font-medium">FAQ Enedis</span>}
            </Link>

            <Link
              to="/api-docs"
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/api-docs'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
              title={sidebarCollapsed ? 'Documentation API' : ''}
              data-tour="nav-api-docs"
            >
              <BookOpen size={20} className="flex-shrink-0" />
              {!sidebarCollapsed && <span className="font-medium">Documentation API</span>}
            </Link>

            {/* Liens documentation externe */}
            <a
              href={isClientMode
                ? 'https://myelectricaldata.github.io/myelectricaldata_new/local-client/'
                : 'https://myelectricaldata.github.io/myelectricaldata_new/server-mode/'}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors hover:bg-gray-100 dark:hover:bg-gray-700"
              title={sidebarCollapsed ? 'Documentation' : ''}
            >
              <ExternalLink size={20} className="flex-shrink-0" />
              {!sidebarCollapsed && (
                <span className="font-medium">
                  {isClientMode ? 'Docs Client' : 'Docs Serveur'}
                </span>
              )}
            </a>

            {/* Lien vers la passerelle (simulateur, contributions, compte) - mode client */}
            {isClientMode && (
              <a
                href="https://www.v2.myelectricaldata.fr/dashboard"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors hover:bg-gray-100 dark:hover:bg-gray-700"
                title={sidebarCollapsed ? 'Passerelle' : ''}
              >
                <ExternalLink size={20} className="flex-shrink-0" />
                {!sidebarCollapsed && <span className="font-medium">Passerelle</span>}
              </a>
            )}
          </div>

          {/* User Actions with separator */}
          <div className="border-t border-gray-300 dark:border-gray-600 pt-1 mt-1">
            <button
              onClick={toggleTheme}
              className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
              title={sidebarCollapsed ? (isDark ? 'Mode clair' : 'Mode sombre') : ''}
            >
              {isDark ? <Sun size={20} className="flex-shrink-0" /> : <Moon size={20} className="flex-shrink-0" />}
              {!sidebarCollapsed && <span className="font-medium">{isDark ? 'Mode clair' : 'Mode sombre'}</span>}
            </button>

            {/* Settings link - Server mode only */}
            {isServerMode && (
              <Link
                to="/settings"
                className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                  location.pathname === '/settings'
                    ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                    : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                }`}
                title={sidebarCollapsed ? 'Mon compte' : ''}
                data-tour="nav-settings"
              >
                <UserCircle size={20} className="flex-shrink-0" />
                {!sidebarCollapsed && <span className="font-medium">Mon compte</span>}
              </Link>
            )}

            {/* Preferences link - Client mode only */}
            {isClientMode && (
              <Link
                to="/preferences"
                className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                  location.pathname === '/preferences'
                    ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                    : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                }`}
                title={sidebarCollapsed ? 'Préférences' : ''}
              >
                <SlidersHorizontal size={20} className="flex-shrink-0" />
                {!sidebarCollapsed && <span className="font-medium">Préférences</span>}
              </Link>
            )}

            {/* Logout button - Server mode only */}
            {isServerMode && user && (
              <button
                onClick={logout}
                className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-red-50 dark:hover:bg-red-900/20 text-red-600 dark:text-red-400 transition-colors"
                title={sidebarCollapsed ? 'Déconnexion' : ''}
              >
                <LogOut size={20} className="flex-shrink-0" />
                {!sidebarCollapsed && <span className="font-medium">Déconnexion</span>}
              </button>
            )}
          </div>

          {/* User info at the very bottom - Server mode only */}
          {isServerMode && user && !sidebarCollapsed && (
            <div className="px-3 py-2 text-xs text-gray-600 dark:text-gray-400 border-t border-gray-300 dark:border-gray-600 mt-2 pt-2">
              <p className="font-medium truncate">{user.email}</p>
            </div>
          )}
        </div>
      </aside>

      {/* Mobile Menu Button */}
      <button
        onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
        className="md:hidden fixed top-[12px] left-4 z-50 p-2 rounded-md bg-white dark:bg-gray-800 border border-gray-300 dark:border-gray-700 shadow-lg"
        aria-label="Menu"
      >
        {mobileMenuOpen ? <X size={24} /> : <Menu size={24} />}
      </button>

      {/* Mobile Menu Overlay */}
      {mobileMenuOpen && (
        <div
          className="md:hidden fixed inset-0 bg-black/50 z-40"
          onClick={() => setMobileMenuOpen(false)}
        />
      )}

      {/* Mobile Menu */}
      <aside className={`md:hidden flex flex-col fixed top-0 left-0 bottom-0 w-64 bg-white dark:bg-gray-800 border-r border-gray-300 dark:border-gray-700 z-50 transform transition-transform duration-300 ${mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'}`}>
        {/* Logo */}
        <div className="h-16 flex-shrink-0 flex items-center px-4 border-b border-gray-300 dark:border-gray-700">
          <Link to="/" onClick={() => setMobileMenuOpen(false)}>
            <img src={isDark ? "/logo-full-white.png" : "/logo-full-black.png"} alt="MyElectricalData" className="h-10 w-auto" />
          </Link>
        </div>

        {/* Navigation */}
        <nav className="flex-1 min-h-0 overflow-y-auto overscroll-contain py-4">
          <div className="space-y-1 px-2">
            {/* Dashboard */}
            <Link
              to="/dashboard"
              onClick={() => setMobileMenuOpen(false)}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/dashboard'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
            >
              <Home size={20} />
              <span className="font-medium">Tableau de bord</span>
            </Link>

            {/* Consumption Menu with Dropdown - Mobile */}
            <div>
              {/* Toggles the submenu only: no navigation, the mobile menu stays open (MED-157) */}
              <button
                type="button"
                onClick={() => setConsumptionMenuOpen(!consumptionMenuOpen)}
                aria-expanded={consumptionMenuOpen}
                className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors text-left ${
                  isConsumptionPage
                    ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                    : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                }`}
              >
                <TrendingUp size={20} />
                <span className="font-medium flex-1">Consommation</span>
                <ChevronDown
                  size={16}
                  className={`transition-transform duration-200 ${consumptionMenuOpen ? 'rotate-180' : ''}`}
                />
              </button>
              {/* Submenu */}
              {consumptionMenuOpen && (
                <div className="ml-4 mt-1 space-y-1">
                  {consumptionSubItems.map((subItem) => (
                    <Link
                      key={subItem.to}
                      to={subItem.to}
                      onClick={() => setMobileMenuOpen(false)}
                      className={`flex items-center gap-3 px-3 py-2 rounded-md transition-colors ${
                        location.pathname === subItem.to
                          ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                          : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                      }`}
                    >
                      <subItem.icon size={16} />
                      <span className="font-medium text-sm">{subItem.label}</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>

            {/* Other menu items */}
            {menuItems
              .filter(item => item.to !== '/dashboard')
              .filter(item => !item.serverOnly || isServerMode)
              .map((item) => {
                const isActive = item.to === '/contribute'
                  ? location.pathname.startsWith('/contribute')
                  : location.pathname === item.to
                const showBadge = item.hasBadge && unreadContributionsCount > 0
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    onClick={() => setMobileMenuOpen(false)}
                    className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                      isActive
                        ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                  >
                    <item.icon size={20} />
                    <span className="font-medium">{item.label}</span>
                    {showBadge && (
                      <span className="ml-auto flex h-5 min-w-[20px] items-center justify-center rounded-full bg-orange-500 px-1.5 text-xs font-bold text-white">
                        {unreadContributionsCount > 99 ? '99+' : unreadContributionsCount}
                      </span>
                    )}
                  </Link>
                )
              })}

            {isServerMode && canAccessAdmin() && (
              <>
                <div className="border-t border-gray-300 dark:border-gray-600 my-2" />
                <div>
                  <div
                    className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                      location.pathname.startsWith('/admin')
                        ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                    }`}
                  >
                    <Link
                      to="/admin"
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex items-center gap-3 flex-1"
                    >
                      <Shield size={20} />
                      <span className="font-medium">Administration</span>
                    </Link>
                    <button
                      onClick={() => setAdminMenuOpen(!adminMenuOpen)}
                      className="p-1 hover:bg-gray-200 dark:hover:bg-gray-600 rounded transition-colors"
                      aria-label="Ouvrir le sous-menu"
                    >
                      <ChevronDown
                        size={16}
                        className={`transition-transform duration-200 ${adminMenuOpen ? 'rotate-180' : ''}`}
                      />
                    </button>
                  </div>
                  {/* Submenu */}
                  {adminMenuOpen && (
                    <div className="ml-4 mt-1 space-y-1">
                      {adminSubItems.map((subItem) => (
                        <Link
                          key={subItem.to}
                          to={subItem.to}
                          onClick={() => setMobileMenuOpen(false)}
                          className={`flex items-center justify-between px-3 py-2 rounded-md transition-colors ${
                            location.pathname === subItem.to
                              ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                              : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                          }`}
                        >
                          <span className="font-medium text-sm">{subItem.label}</span>
                          {subItem.badgeCount && subItem.badgeCount > 0 && (
                            <span className="flex h-5 min-w-[20px] items-center justify-center rounded-full bg-orange-500 px-1.5 text-xs font-bold text-white">
                              {subItem.badgeCount > 99 ? '99+' : subItem.badgeCount}
                            </span>
                          )}
                        </Link>
                      ))}
                      {/* Version display */}
                      <div className="border-t border-gray-200 dark:border-gray-600 mt-1 pt-1 px-3 py-1.5 space-y-0.5">
                        <div className="text-xs text-gray-500 dark:text-gray-400">
                          <span className="text-gray-400 dark:text-gray-500">Front:</span> v{frontendVersion}
                        </div>
                        {backendVersion && (
                          <div className="text-xs text-gray-500 dark:text-gray-400">
                            <span className="text-gray-400 dark:text-gray-500">Back:</span> v{backendVersion}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* Clear Cache Button (Admin only) */}
                <button
                  onClick={() => {
                    setMobileMenuOpen(false)
                    handleClearCache()
                  }}
                  disabled={isClearingCache}
                  className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-red-50 dark:hover:bg-red-900/20 text-red-600 dark:text-red-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Trash2 size={20} />
                  <span className="font-medium">Vider le cache</span>
                </button>
              </>
            )}

            {/* Export Links - Client mode only */}
            {isClientMode && (
              <>
                <div className="border-t border-gray-300 dark:border-gray-600 my-2" />
                <Link
                  to="/home-assistant"
                  onClick={() => setMobileMenuOpen(false)}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/home-assistant'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                >
                  <Home size={20} />
                  <span className="font-medium">Home Assistant</span>
                </Link>
                <Link
                  to="/mqtt"
                  onClick={() => setMobileMenuOpen(false)}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/mqtt'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                >
                  <Radio size={20} />
                  <span className="font-medium">MQTT</span>
                </Link>
                <Link
                  to="/victoriametrics"
                  onClick={() => setMobileMenuOpen(false)}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                    location.pathname === '/victoriametrics'
                      ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                      : 'hover:bg-gray-100 dark:hover:bg-gray-700'
                  }`}
                >
                  <Database size={20} />
                  <span className="font-medium">VictoriaMetrics</span>
                </Link>
              </>
            )}
          </div>
        </nav>

        {/* Bottom Actions */}
        <div className="flex-shrink-0 border-t border-gray-300 dark:border-gray-700 p-2 space-y-1 max-h-[50vh] overflow-y-auto overscroll-contain">
          {/* User info - Server mode only */}
          {isServerMode && user && (
            <div className="px-3 py-2 text-xs text-gray-600 dark:text-gray-400 border-b border-gray-300 dark:border-gray-600 mb-2 pb-2">
              <p className="font-medium truncate">{user.email}</p>
            </div>
          )}

          {/* Settings link - Server mode only */}
          {isServerMode && (
            <Link
              to="/settings"
              onClick={() => setMobileMenuOpen(false)}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/settings'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
            >
              <UserCircle size={20} />
              <span className="font-medium">Mon compte</span>
            </Link>
          )}

          {/* Preferences link - Client mode only */}
          {isClientMode && (
            <Link
              to="/preferences"
              onClick={() => setMobileMenuOpen(false)}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/preferences'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
            >
              <SlidersHorizontal size={20} />
              <span className="font-medium">Préférences</span>
            </Link>
          )}

          <button
            onClick={() => {
              toggleTheme()
              setMobileMenuOpen(false)
            }}
            className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
          >
            {isDark ? <Sun size={20} /> : <Moon size={20} />}
            <span className="font-medium">{isDark ? 'Mode clair' : 'Mode sombre'}</span>
          </button>

          {/* FAQ and Documentation - separator only in server mode */}
          <div className={isServerMode ? 'border-t border-gray-300 dark:border-gray-600 pt-1 mt-1' : ''}>
            <Link
              to="/faq"
              onClick={() => setMobileMenuOpen(false)}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/faq'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
            >
              <HelpCircle size={20} />
              <span className="font-medium">FAQ Enedis</span>
            </Link>

            <Link
              to="/api-docs"
              onClick={() => setMobileMenuOpen(false)}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors ${
                location.pathname === '/api-docs'
                  ? 'bg-primary-100 dark:bg-primary-900/30 text-primary-600 dark:text-primary-400'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-700'
              }`}
            >
              <BookOpen size={20} />
              <span className="font-medium">Documentation API</span>
            </Link>

            {/* Lien documentation externe */}
            <a
              href={isClientMode
                ? 'https://myelectricaldata.github.io/myelectricaldata_new/local-client/'
                : 'https://myelectricaldata.github.io/myelectricaldata_new/server-mode/'}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors hover:bg-gray-100 dark:hover:bg-gray-700"
              onClick={() => setMobileMenuOpen(false)}
            >
              <ExternalLink size={20} />
              <span className="font-medium">
                {isClientMode ? 'Docs Client' : 'Docs Serveur'}
              </span>
            </a>

            {/* Lien vers la passerelle (simulateur, contributions, compte) - mode client */}
            {isClientMode && (
              <a
                href="https://www.v2.myelectricaldata.fr/dashboard"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-3 px-3 py-2.5 rounded-md transition-colors hover:bg-gray-100 dark:hover:bg-gray-700"
                onClick={() => setMobileMenuOpen(false)}
              >
                <ExternalLink size={20} />
                <span className="font-medium">Passerelle</span>
              </a>
            )}
          </div>

          {/* Logout button - Server mode only */}
          {isServerMode && user && (
            <button
              onClick={() => {
                logout()
                setMobileMenuOpen(false)
              }}
              className="w-full flex items-center gap-3 px-3 py-2.5 rounded-md hover:bg-red-50 dark:hover:bg-red-900/20 text-red-600 dark:text-red-400 transition-colors"
            >
              <LogOut size={20} />
              <span className="font-medium">Déconnexion</span>
            </button>
          )}
        </div>
      </aside>

      {/* Main Content Area */}
      <div className={`flex-1 flex flex-col min-w-0 transition-all duration-300 ${sidebarCollapsed ? 'md:ml-16' : 'md:ml-56'}`}>
        {/* Header sticky : PageHeader + Tabs (si présents) */}
        <div className="sticky top-0 z-20 flex-shrink-0">
          <PageHeader />
          {location.pathname.startsWith('/admin') && <AdminTabs />}
          {location.pathname.startsWith('/api-docs') && <ApiDocsTabs />}
          {isConsumptionPage && <ConsumptionTabs />}
          {location.pathname.startsWith('/contribute') && <ContributeTabs />}
        </div>

        {/* Main Content */}
        <main className={`flex-1 bg-gray-50 dark:bg-gray-900 ${isAdminLogsPage ? 'overflow-hidden' : 'overflow-y-auto'}`}>
          <div className={`container mx-auto px-3 sm:px-4 lg:px-6 max-w-[1920px] ${isAdminLogsPage ? 'h-full pb-0' : 'pb-6'} pt-4`}>
            <PageTransition key={location.pathname}>
              {children}
            </PageTransition>

            {/* Spacer to push footer down - only on desktop */}
            {!isAdminLogsPage && <div className="hidden md:block pb-20"></div>}
          </div>
        </main>

        {/* Footer - Fixed at bottom - Hidden on mobile */}
        <footer className={`hidden md:fixed bottom-0 right-0 bg-white dark:bg-gray-800 border-t border-gray-300 dark:border-gray-700 z-30 transition-all duration-300 ${sidebarCollapsed ? 'left-0 md:left-16' : 'left-0 md:left-56'}`}>
          <div className="container mx-auto px-3 sm:px-4 lg:px-6 py-3 max-w-[1920px]">
            <div className={`flex flex-col sm:flex-row items-center gap-4 ${isServerMode ? 'justify-between' : 'justify-center'}`}>
              <p className="text-sm text-gray-600 dark:text-gray-400">
                © 2025 MyElectricalData - Passerelle API Enedis
              </p>
              {/* Donation button - Server mode only */}
              {isServerMode && (
                <button
                  onClick={() => setShowDonationModal(true)}
                  className="flex items-center space-x-2 px-4 py-2 rounded-lg bg-gradient-to-r from-pink-500 to-rose-500 hover:from-pink-600 hover:to-rose-600 text-white font-medium shadow-lg hover:shadow-xl transition-all transform hover:scale-105"
                >
                  <Heart size={18} className="fill-current" />
                  <span>Faire un don</span>
                </button>
              )}
            </div>
          </div>
        </footer>
      </div>

      {/* Donation Modal */}
      <DonationModal isOpen={showDonationModal} onClose={() => setShowDonationModal(false)} />
    </div>
  )
}

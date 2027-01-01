%define debug_package %{nil}
%define _build_id_links none
%define __brp_compress %{nil}

Name:           kcalc
Version:        26.12.0
Release:        1
Summary:        Scientific calculator
License:        GPL-2.0-or-later
URL:            https://apps.kde.org/kcalc
Source0:        https://download.kde.org/stable/release-service/26.12.0/src/kcalc-26.12.0.tar.xz
Source1:        kcalc.files
BuildRequires:  cmake
BuildRequires:  extra-cmake-modules
BuildRequires:  gcc
BuildRequires:  gettext
BuildRequires:  gmp-devel
BuildRequires:  kf6-kcolorscheme
BuildRequires:  kf6-kconfig
BuildRequires:  kf6-kconfigwidgets
BuildRequires:  kf6-kcoreaddons
BuildRequires:  kf6-kcrash
BuildRequires:  kf6-kguiaddons
BuildRequires:  kf6-ki18n
BuildRequires:  kf6-kiconthemes
BuildRequires:  kf6-knotifications
BuildRequires:  kf6-kxmlgui
BuildRequires:  ninja
BuildRequires:  qt6-qtbase

%description
KCalc is the scientific calculator for the KDE desktop.

%prep
%setup -q -n kcalc-%{version}

%build
cmake -S . -B _b -G Ninja \
    -DCMAKE_INSTALL_PREFIX=/usr \
    -DCMAKE_INSTALL_LIBDIR=lib64 \
    -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF \
    -DBUILD_QCH=OFF \
    -DKDE_SKIP_TEST_SETTINGS=ON \
    -DBUILD_PYTHON_BINDINGS=OFF \
    -DCMAKE_PREFIX_PATH=/usr
cmake --build _b --parallel 8

%install
DESTDIR=%{buildroot} cmake --install _b

%files -f %{_sourcedir}/kcalc.files

%changelog
* Fri Jan 01 2027 Mesky <maintainer@lunareth.local> - 26.12.0-1
- Initial Lunareth RPM build

Name:           expat
Version:        2.10.0
Release:        1
Summary:        XML parsing library
License:        MIT
URL:            https://libexpat.github.io/
Source0:        https://github.com/libexpat/libexpat/releases/download/R_%{version}/expat-%{version}.tar.xz

BuildRequires:  cmake
BuildRequires:  gcc
BuildRequires:  make

Provides:       libexpat.so.1()(64bit)

%description
Expat is a stream-oriented XML parser library written in C.

%package devel
Summary: Development files for Expat
Requires: %{name}%{?_isa} = %{version}-%{release}

%description devel
Headers and development files for Expat.

%prep
%autosetup -n expat-%{version}

%build
cmake -S . -B build \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/usr \
    -DCMAKE_INSTALL_LIBDIR=lib64 \
    -DEXPAT_BUILD_TESTS=ON \
    -DEXPAT_BUILD_EXAMPLES=ON

cmake --build build --parallel

%check
ctest --test-dir build --output-on-failure

%install
DESTDIR=%{buildroot} cmake --install build

%files
/usr/lib64/libexpat.so.*
/usr/bin/xmlwf
/usr/share/doc/expat/
/usr/share/man/man1/xmlwf.1.gz

%files devel
/usr/include/expat.h
/usr/include/expat_external.h
/usr/include/expat_config.h
/usr/lib64/libexpat.so
/usr/lib64/pkgconfig/expat.pc
/usr/lib64/cmake/expat-%{version}/

%changelog
* Thu Nov 12 2026 Mesky <maintainer@lunareth.local> - 2.10.0-1
- Initial Lunareth RPM build

pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()
moduledir = pkgdatadir / 'reqlab'
gnome = import('gnome')

gnome.compile_resources('reqlab',
  'reqlab.gresource.xml',
  gresource_bundle: true,
  install: true,
  install_dir: pkgdatadir,
)

python = import('python')

conf = configuration_data()
conf.set('PYTHON', python.find_installation('python3').full_path())
conf.set('VERSION', meson.project_version())
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)

configure_file(
  input: 'reqlab.in',
  output: 'reqlab',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x'
)

reqlab_sources = [
  '__init__.py',
  'main.py',
  'window.py',
]

install_data(reqlab_sources, install_dir: moduledir)

reqlab_core_sources = [
  'core/__init__.py',
  'core/assertions.py',
  'core/chaining.py',
  'core/http_client.py',
  'core/request_builder.py',
  'core/response_parser.py',
  'core/variables.py',
]

install_data(reqlab_core_sources, install_dir: moduledir / 'core')

reqlab_database_sources = [
  'database/__init__.py',
  'database/connection.py',
  'database/models.py',
  'database/repository.py',
]

install_data(reqlab_database_sources, install_dir: moduledir / 'database')

reqlab_services_sources = [
  'services/__init__.py',
  'services/export_service.py',
  'services/secret_service.py',
]

install_data(reqlab_services_sources, install_dir: moduledir / 'services')

reqlab_views_sources = [
  'views/__init__.py',
  'views/code_view.py',
  'views/collections_view.py',
  'views/environments_view.py',
  'views/history_view.py',
  'views/key_value_editor.py',
  'views/request_view.py',
  'views/response_view.py',
]

install_data(reqlab_views_sources, install_dir: moduledir / 'views')

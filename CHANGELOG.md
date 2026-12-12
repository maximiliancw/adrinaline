# Changelog

## [1.3.1](https://github.com/maximiliancw/adrinaline/compare/v1.3.0...v1.3.1) (2026-12-12)


### Bug Fixes

* **cli:** check --fields against a fixed field list, not the printed data ([66b22a8](https://github.com/maximiliancw/adrinaline/commit/66b22a8c542fd3cc50e615f2c6088591ab8ca0d4))


### Code Refactoring

* **extract:** guard broken frontmatter inside extract() and drop dead lenient parsing ([063b401](https://github.com/maximiliancw/adrinaline/commit/063b40193137978bab7db3915e2af472b77fe0a2)), closes [#130](https://github.com/maximiliancw/adrinaline/issues/130)

## [1.3.0](https://github.com/maximiliancw/adrinaline/compare/v1.2.2...v1.3.0) (2026-12-12)


### Features

* **cli:** add adr scope to edit the scope of an existing ADR ([85adfbb](https://github.com/maximiliancw/adrinaline/commit/85adfbb3889fe58df6f00fed58e20e772728fec5)), closes [#81](https://github.com/maximiliancw/adrinaline/issues/81)
* **cli:** add show --no-body and --fields to project JSON ([1bd805b](https://github.com/maximiliancw/adrinaline/commit/1bd805b0894e8cb262942224c91800dbff77d4a6)), closes [#92](https://github.com/maximiliancw/adrinaline/issues/92)


### Bug Fixes

* **cli:** reject a blank glob in adr scope ([f91b56f](https://github.com/maximiliancw/adrinaline/commit/f91b56fe36c5fd946debc2b6476e7ea8e20dcd8f))
* **import:** report the YAML error of a foreign-named file with broken frontmatter ([526f13e](https://github.com/maximiliancw/adrinaline/commit/526f13ed6a6f869d58c42d8a47c237cae0f5dd1d))
* **release:** make failed-job re-runs find their artifacts ([4dcf341](https://github.com/maximiliancw/adrinaline/commit/4dcf341365ef9af6c0e184ce8d0800427609f737))


### Code Refactoring

* **cli:** move the scope write into repo.set_scope ([c6f621c](https://github.com/maximiliancw/adrinaline/commit/c6f621c480308c7b8859be446cd3d74389bfc10e))

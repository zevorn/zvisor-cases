# SPDX-License-Identifier: Apache-2.0

if(EXISTS "${SRC}")
  get_filename_component(_dst_dir "${DST}" DIRECTORY)
  file(MAKE_DIRECTORY "${_dst_dir}")
  file(COPY_FILE "${SRC}" "${DST}")
endif()

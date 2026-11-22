// Research adapter for the upstream production assertion macro.
#pragma once
#include <cassert>
#define SCORE_LANGUAGE_FUTURECPP_ASSERT_PRD_MESSAGE(expression, message) assert(expression)

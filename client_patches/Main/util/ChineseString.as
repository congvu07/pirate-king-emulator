// Pirate King emulator client patch: big numbers as 1.5 k / 12.3 m / 2 b instead of the Chinese 10,000-based
// "Vạn" / "Triệu" units. The rest of the class is the original (decompiled). Built by tools/patch_client.py.
package util
{
   import flash.utils.ByteArray;
   
   public class ChineseString
   {
      
      public static var LEVELS:Array = ["","k","m","b","t"];
      
      public static var ingoreLevel:int = -1;
      
      public function ChineseString()
      {
         super();
      }
      
      public static function convertString(param1:String) : String
      {
         var _loc2_:int = param1.length;
         var _loc3_:String = "";
         var _loc4_:int = 0;
         while(_loc4_ < _loc2_)
         {
            _loc3_ += convertChar(param1.charAt(_loc4_));
            _loc4_++;
         }
         return _loc3_;
      }
      
      public static function convertChar(param1:String) : String
      {
         var _loc2_:ByteArray = new ByteArray();
         _loc2_.writeMultiByte(param1.charAt(0),"cn-gb");
         var _loc3_:int = _loc2_[0] << 8;
         _loc3_ += _loc2_[1];
         if(isIn(45217,45252,_loc3_))
         {
            return "a";
         }
         if(isIn(45253,45760,_loc3_))
         {
            return "b";
         }
         if(isIn(45761,46317,_loc3_))
         {
            return "c";
         }
         if(isIn(46318,46825,_loc3_))
         {
            return "d";
         }
         if(isIn(46826,47009,_loc3_))
         {
            return "e";
         }
         if(isIn(47010,47296,_loc3_))
         {
            return "f";
         }
         if(isIn(47297,47613,_loc3_))
         {
            return "g";
         }
         if(isIn(47614,48118,_loc3_))
         {
            return "h";
         }
         if(isIn(48119,49061,_loc3_))
         {
            return "j";
         }
         if(isIn(49062,49323,_loc3_))
         {
            return "k";
         }
         if(isIn(49324,49895,_loc3_))
         {
            return "l";
         }
         if(isIn(49896,50370,_loc3_))
         {
            return "m";
         }
         if(isIn(50371,50613,_loc3_))
         {
            return "n";
         }
         if(isIn(50614,50621,_loc3_))
         {
            return "o";
         }
         if(isIn(50622,50905,_loc3_))
         {
            return "p";
         }
         if(isIn(50906,51386,_loc3_))
         {
            return "q";
         }
         if(isIn(51387,51445,_loc3_))
         {
            return "r";
         }
         if(isIn(51446,52208,_loc3_))
         {
            return "s";
         }
         if(isIn(52218,52697,_loc3_))
         {
            return "t";
         }
         if(isIn(52698,52979,_loc3_))
         {
            return "w";
         }
         if(isIn(52980,53640,_loc3_))
         {
            return "x";
         }
         if(isIn(53689,54480,_loc3_))
         {
            return "y";
         }
         if(isIn(54481,55289,_loc3_))
         {
            return "z";
         }
         return "0";
      }
      
      private static function isIn(param1:int, param2:int, param3:int) : Boolean
      {
         return param3 >= param1 && param3 <= param2;
      }
      
      public static function isChinese(param1:String) : Boolean
      {
         if(convertChar(param1) == "0")
         {
            return false;
         }
         return true;
      }
      
      public static function sort(param1:Array, param2:String = "") : Array
      {
         var _loc6_:* = undefined;
         var _loc7_:int = 0;
         var _loc8_:int = 0;
         var _loc9_:Object = null;
         var _loc3_:ByteArray = new ByteArray();
         var _loc4_:Array = [];
         var _loc5_:Array = [];
         for each(_loc6_ in param1)
         {
            if(param2 == "")
            {
               _loc3_.writeMultiByte(String(_loc6_).charAt(0),"gb2312");
            }
            else
            {
               _loc3_.writeMultiByte(String(_loc6_[param2]).charAt(0),"gb2312");
            }
         }
         _loc3_.position = 0;
         _loc7_ = _loc3_.length / 2;
         _loc8_ = 0;
         while(_loc8_ < _loc7_)
         {
            _loc4_[_loc4_.length] = {
               "a":_loc3_[_loc8_ * 2],
               "b":_loc3_[_loc8_ * 2 + 1],
               "c":param1[_loc8_]
            };
            _loc8_++;
         }
         _loc4_.sortOn(["a","b"],[Array.DESCENDING | Array.NUMERIC]);
         for each(_loc9_ in _loc4_)
         {
            _loc5_[_loc5_.length] = _loc9_.c;
         }
         return _loc5_;
      }
      
      public static function shortNum(param1:Number) : String
      {
         var _loc2_:Number = Math.abs(param1);
         var _loc3_:int = 0;
         var _loc4_:Number = NaN;
         if(isNaN(param1) || _loc2_ < 1000)
         {
            return param1.toString();
         }
         while(_loc2_ >= 1000 && _loc3_ < LEVELS.length - 1)
         {
            _loc2_ /= 1000;
            _loc3_++;
         }
         if(_loc2_ < 10)
         {
            _loc4_ = Math.floor(_loc2_ * 100) / 100;
         }
         else if(_loc2_ < 100)
         {
            _loc4_ = Math.floor(_loc2_ * 10) / 10;
         }
         else
         {
            _loc4_ = Math.floor(_loc2_);
         }
         return (param1 < 0 ? "-" : "") + _loc4_.toString() + " " + LEVELS[_loc3_];
      }
      
      public static function desNumInSingle(param1:Number, param2:String = "k", param3:String = "m", param4:uint = 1) : String
      {
         return shortNum(param1);
      }
      
      public static function desNum(param1:Number, param2:int = -1, param3:Array = null) : String
      {
         return shortNum(param1);
      }
      
      public static function convertIntegerStr(param1:String) : String
      {
         return shortNum(Number(param1));
      }
      
      public static function numFloorToString(param1:Number, param2:int = 10000) : String
      {
         return shortNum(param1);
      }
      
      public static function desNumbyScale(param1:Number, param2:int = 1, param3:uint = 0, param4:Boolean = false, param5:int = -1, param6:int = 1) : String
      {
         if(param1 < param2)
         {
            return param1.toString();
         }
         return shortNum(param1);
      }
      
      private static function cutZero(param1:String) : String
      {
         var _loc3_:String = null;
         var _loc2_:Boolean = true;
         while(_loc2_)
         {
            _loc3_ = param1.charAt(param1.length - 1);
            if(param1.indexOf(".") != -1 && _loc3_ == "0")
            {
               param1 = param1.substr(0,param1.length - 1);
            }
            else if(_loc3_ == ".")
            {
               param1 = param1.substr(0,param1.length - 1);
               _loc2_ = false;
            }
            else
            {
               _loc2_ = false;
            }
         }
         return param1;
      }
   }
}

